"""Independent reserve client using curses or the optional Tk runtime."""

from pathlib import PurePosixPath

from .formats import safe_label
from .local import LocalRoot, join, validate_new_name


class Reserve:
    def __init__(self, manager, destination=None):
        self.manager = manager
        self.destination = destination
        self.path = "/"
        self.entries = []
        self.position = 0
        self.message = ""
        self.reload()

    def reload(self):
        self.entries = self.manager.list(self.path)
        self.position = min(self.position, max(0, len(self.entries) - 1))

    def resolve(self, action):
        if action == "parent":
            return str(PurePosixPath(self.path).parent)
        if self.entries and self.entries[self.position]["kind"] == "folder":
            return self.entries[self.position]["path"]
        return self.path

    def go(self, action):
        self.path = self.resolve(action)
        self.position = 0
        self.reload()

    def selected(self):
        if not self.entries:
            raise ValueError("Выберите объект")
        return self.entries[self.position]

    def action(self, mode, value=""):
        if mode == "mkdir":
            validate_new_name(value)
            self.manager.create(join(self.path, value), directory=True)
        else:
            entry = self.selected()
            source = entry["path"]
            if mode == "export" and self.destination:
                self.manager.export_file(source, self.destination, value)
            elif mode == "trash":
                self.manager.trash(source)
            elif mode == "copy":
                self.manager.copy(source, value)
            elif mode == "move":
                self.manager.move(source, value)
            else:
                raise ValueError("Неизвестная операция")
        self.reload()
        return "Готово"


def tui(screen, shell):
    import curses

    curses.curs_set(0)
    screen.keypad(True)
    messages = {"c": ("copy", "Путь назначения"), "m": ("move", "Новый абсолютный путь"),
                "n": ("mkdir", "Имя папки"), "d": ("trash", "Введите ДА для корзины")}

    if shell.destination:
        messages["e"] = ("export", "Путь назначения на выбранном экспортном томе")

    def write(row, text, style=0):
        height, width = screen.getmaxyx()
        if 0 <= row < height - 1 and width > 2:
            try:
                screen.addnstr(row, 0, text, width - 2, style)
            except curses.error:
                pass

    while True:
        screen.erase()
        height, _ = screen.getmaxyx()
        write(0, "UniFA • Резервный режим", curses.A_BOLD)
        write(1, safe_label(shell.path))
        write(2, "↑↓ Выбор  Enter Открыть  Backspace Вверх  i Свойства  q Выход")
        if not shell.manager.root.read_only:
            export = "  e Экспорт" if shell.destination else ""
            write(3, "c Копировать  m Переместить  n Новая папка  d В корзину" + export)
        first = max(0, shell.position - max(0, height - 8))
        for index, row in enumerate(shell.entries[first:first + max(0, height - 6)], first):
            prefix = "[+] " if row["kind"] == "folder" else "    "
            write(index - first + 4, prefix + safe_label(row["name"]),
                  curses.A_REVERSE if index == shell.position else 0)
        write(height - 2, safe_label(shell.message))
        screen.refresh()
        key = screen.getch()
        try:
            if key in {ord("q"), 27}:
                return 0
            if key == curses.KEY_UP:
                shell.position = max(0, shell.position - 1)
            elif key == curses.KEY_DOWN:
                shell.position = min(max(0, len(shell.entries) - 1), shell.position + 1)
            elif key in {10, 13, curses.KEY_ENTER}:
                shell.go("open")
            elif key in {127, 8, curses.KEY_BACKSPACE}:
                shell.go("parent")
            elif key == ord("i"):
                entry = shell.selected()
                shell.message = f"{entry['kind']} · {entry['size']} Б · {entry['path']}"
            elif key in map(ord, messages) and not shell.manager.root.read_only:
                action, prompt = messages[chr(key)]
                write(height - 2, prompt + " ")
                screen.clrtoeol()
                curses.echo()
                curses.curs_set(1)
                try:
                    value = screen.getstr().decode()
                finally:
                    curses.noecho()
                    curses.curs_set(0)
                if action != "trash" or value == "ДА":
                    shell.message = shell.action(action, value)
        except (OSError, ValueError, RuntimeError) as error:
            shell.message = str(error)


def graphical(shell, *, start=True):
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk
    from datetime import datetime

    window = tk.Tk(className="UniFAReserve")
    window.title("UniFA — Резервный режим")
    window.geometry("860x520")
    window.minsize(690, 360)
    window.configure(background="#edf0f3")
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(".", background="#edf0f3", foreground="#20252c", borderwidth=0)
    style.configure("TButton", background="#dde3e9", padding=(9, 6), relief="flat")
    style.map("TButton", background=[("active", "#cdd6df")])
    style.configure("Treeview", background="#ffffff", fieldbackground="#ffffff", rowheight=27, borderwidth=0)
    style.configure("Treeview.Heading", background="#dde3e9", padding=(8, 6), relief="flat")
    style.map("Treeview", background=[("selected", "#ad172e")], foreground=[("selected", "#ffffff")])
    frame = ttk.Frame(window, padding=16)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="UniFA · Резервный режим", font=("TkDefaultFont", 16, "bold")).pack(anchor="w", pady=(0, 10))
    address = tk.StringVar()
    ttk.Label(frame, textvariable=address).pack(anchor="w", pady=(0, 8))
    actions = ttk.Frame(frame)
    actions.pack(fill="x", pady=(0, 10))
    body = ttk.Frame(frame)
    body.pack(fill="both", expand=True)
    table = ttk.Treeview(body, columns=("type", "size", "modified"), selectmode="browse")
    table.heading("#0", text="Имя")
    table.column("#0", width=265)
    for col, label, width in (("type", "Тип", 90), ("size", "Байт", 85), ("modified", "Изменён", 150)):
        table.heading(col, text=label)
        table.column(col, width=width, stretch=False)
    scroll = ttk.Scrollbar(body, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status).pack(anchor="w", pady=(10, 0))

    def render():
        table.delete(*table.get_children())
        address.set("Путь  " + safe_label(shell.path))
        for index, entry in enumerate(shell.entries):
            try:
                modified = datetime.fromtimestamp(entry["modified_ns"] / 1e9).strftime("%d.%m.%Y %H:%M")
            except (OSError, ValueError, OverflowError):
                modified = "—"
            folder = entry["kind"] == "folder"
            table.insert("", "end", iid=str(index), text=safe_label(entry["name"]),
                         values=("Папка" if folder else "Файл", "" if folder else entry["size"], modified))
        status.set(f"Объектов {len(shell.entries)}" + ("  ·  Только чтение" if shell.manager.root.read_only else ""))

    def selected():
        if not table.selection():
            raise ValueError("Выберите объект")
        shell.position = int(table.selection()[0])
        return shell.selected()

    def navigate(mode):
        try:
            if mode == "open":
                selected()
            shell.go(mode)
            render()
        except (OSError, ValueError) as error:
            status.set(safe_label(str(error)))

    def operate(mode):
        try:
            entry = selected() if mode != "mkdir" else None
            if mode == "trash":
                if not messagebox.askyesno("Корзина", "Переместить выбранный объект?", parent=window):
                    return
                value = ""
            else:
                prompt = "Имя папки" if mode == "mkdir" else "Абсолютный логический путь назначения"
                value = simpledialog.askstring("UniFA", prompt, parent=window,
                                               initialvalue="" if entry is None else safe_label(entry["path"]))
                if value is None:
                    return
            shell.action(mode, value)
            render()
        except (OSError, ValueError, RuntimeError) as error:
            status.set(safe_label(str(error)))

    def properties():
        try:
            entry = selected()
            messagebox.showinfo("Свойства", safe_label(entry["path"]) + f"\n{entry['size']} Б", parent=window)
        except ValueError as error:
            status.set(str(error))

    for text, callback in (("Вверх", lambda: navigate("parent")), ("Открыть", lambda: navigate("open")),
                           ("Свойства", properties), ("Выход", window.destroy)):
        ttk.Button(actions, text=text, command=callback).pack(side="left", padx=(0, 6))
    if not shell.manager.root.read_only:
        for text, mode in (("Копировать", "copy"), ("Переместить", "move"),
                           ("Новая папка", "mkdir"), ("В корзину", "trash")):
            ttk.Button(actions, text=text, command=lambda mode=mode: operate(mode)).pack(side="left", padx=(0, 6))
    table.bind("<Double-1>", lambda _: navigate("open"))
    table.bind("<Return>", lambda _: navigate("open"))
    window.bind("<BackSpace>", lambda _: navigate("parent"))
    if shell.destination and not shell.manager.root.read_only:
        ttk.Button(actions, text="Экспорт", command=lambda: operate("export")).pack(side="left", padx=(0, 6))
    render()
    if start:
        window.mainloop()
        return 0
    return window


def main(manager, use_graphical, export_root=None):
    destination = LocalRoot(export_root) if export_root else None
    try:
        shell = Reserve(manager, destination)
        if use_graphical:
            return graphical(shell)
        import curses
        return curses.wrapper(tui, shell)
    finally:
        if destination:
            destination.close()


def entry():
    import sys
    from .__main__ import main as launch
    from argparse import ArgumentParser
    options = ArgumentParser(prog="unifa-reserve")
    options.add_argument("--root")
    options.add_argument("--state")
    options.add_argument("--export-root")
    options.add_argument("--read-only", action="store_true")
    options.add_argument("--graphical", action="store_true")
    argv = options.parse_args(sys.argv[1:])
    shared = []
    specific = []
    for value, key, destination in ((argv.root, "--root", shared), (argv.state, "--state", shared),
                                    (argv.export_root, "--export-root", specific)):
        if value is not None:
            destination.extend((key, value))
    if argv.read_only:
        shared.append("--read-only")
    if argv.graphical:
        specific.append("--graphical")
    return launch(shared + ["reserve"] + specific)


if __name__ == "__main__":
    raise SystemExit(entry())
