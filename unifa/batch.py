"""Plan and apply same-directory batch renames."""

from contextlib import ExitStack
import os

from .local import Denied, check_name, join, rename_new, snapshot, validate_new_name


def plan(manager, directory, mappings):
    if not isinstance(mappings, list) or not 1 <= len(mappings) <= 1000:
        raise ValueError("Укажите от 1 до 1000 пар имён")
    sources = set()
    targets = set()
    normalized = []
    with manager.root.directory(directory) as fd:
        for pair in mappings:
            if not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(s, str) for s in pair):
                raise ValueError("Требуется пара имени и назначения")
            old, new = pair
            if old in {"", ".", ".."} or "/" in old or "\0" in old:
                raise ValueError("Недопустимое исходное имя")
            check_name(old)
            validate_new_name(new)
            if old in sources or new in targets:
                raise ValueError("Имя повторяется")
            sources.add(old)
            targets.add(new)
            if old == new:
                continue
            entry = manager.root.stat_child(fd, old, join(directory, old))
            normalized.append({"name": old, "target": new, "id": entry["id"]})
        moving = {mapping["name"] for mapping in normalized}
        for mapping in normalized:
            new = mapping["target"]
            try:
                current = os.stat(new, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if new in moving:
                continue
            # A different spelling can address the same object on a case-insensitive
            # filesystem. No other existing entry is eligible for replacement.
            if f"{current.st_dev}:{current.st_ino}" != mapping["id"]:
                raise FileExistsError(new)
    return normalized


def perform(manager, directory, mappings, check):
    records = plan(manager, directory, mappings)
    if not records:
        return []
    with manager.job("rename_batch", directory, directory, check) as job:
        with ExitStack() as stack:
            parent = stack.enter_context(manager.root.directory(directory))
            stage = stack.enter_context(manager.root.private(".unifa-stage", create=True))
            os.mkdir(job, 0o700, dir_fd=stage)
            working = stack.enter_context(manager.root.child_dir(stage, job))
            os.fsync(stage)
            try:
                before = {}
                for mapping in records:
                    info = manager.tree_check(parent, mapping["name"], check)
                    if f"{info.st_dev}:{info.st_ino}" != mapping["id"]:
                        raise Denied("Участник переименования изменился")
                    before[mapping["name"]] = info
                # Save the reverse mapping before the first move. The staging
                # directory is retained if interruption prevents a safe rollback.
                manager.save_job_plan(job, records)
                held = []
                published = []
                try:
                    for index, record in enumerate(records):
                        check()
                        name = record["name"]
                        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                        if snapshot(current) != snapshot(before[name]):
                            raise Denied("Участник переименования изменился")
                        rename_new(parent, name, working, str(index))
                        held.append((index, record))
                        os.fsync(working)
                        os.fsync(parent)
                    check()
                    for index, record in held:
                        rename_new(working, str(index), parent, record["target"])
                        published.append((index, record))
                        os.fsync(parent)
                        os.fsync(working)
                except BaseException:
                    rollback(parent, working, held, published)
                    raise
            finally:
                try:
                    os.rmdir(job, dir_fd=stage)
                    os.fsync(stage)
                except OSError:
                    pass
    return records


def rollback(parent, stage, held, published):
    problem = False
    for index, record in reversed(published):
        try:
            current = os.stat(record["target"], dir_fd=parent, follow_symlinks=False)
            if f"{current.st_dev}:{current.st_ino}" != record["id"]:
                raise Denied("Назначение было изменено извне")
            rename_new(parent, record["target"], stage, str(index))
        except OSError:
            problem = True
    for index, record in reversed(held):
        try:
            rename_new(stage, str(index), parent, record["name"])
        except OSError:
            problem = True
    os.fsync(parent)
    os.fsync(stage)
    if problem:
        raise RuntimeError("Часть файлов сохранена в изолированной области задания")
