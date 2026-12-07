"""Generate screenshots of live GTK/Tk windows with synthetic fixture data."""

from pathlib import Path
import math
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw, ImageGrab, ImageOps

from unifa.browser import Application, GLib, Gtk
from unifa.files import FileManager


def wait(predicate=lambda: True):
    end = time.monotonic() + 8
    context = GLib.MainContext.default()
    observed = None
    while time.monotonic() < end:
        while context.pending():
            context.iteration(False)
        if predicate():
            observed = observed or time.monotonic()
            if time.monotonic() - observed > .65:
                return
        else:
            observed = None
        time.sleep(.015)
    raise RuntimeError("UI was not ready")


def capture(widget, output):
    window = widget.get_window()
    _, x, y = window.get_origin()
    box = (x, y, x + window.get_width(), y + window.get_height())
    image = ImageGrab.grab(bbox=box)
    if all(low == high for low, high in image.getextrema()):
        raise RuntimeError(f"No rendered window pixels in {output.name}")
    image.save(output)


def landscape(path, colors, phase):
    width, height = 450, 285
    image = Image.new("RGB", (width, height))
    sky, water, peak, foreground = colors
    image.paste(ImageOps.colorize(Image.linear_gradient("L").resize((width, height)), sky, water))
    draw = ImageDraw.Draw(image)
    draw.ellipse((304, 42, 354, 92), fill="#efd5a2")
    for layer, color in enumerate((peak, foreground)):
        horizon = [(x, int(160 + layer * 52 + 29 * math.sin(x / 82 + phase + layer)
                            + 14 * math.sin(x / 17 + layer * 3))) for x in range(width + 1)]
        draw.polygon(horizon + [(width, height), (0, height)], fill=color)
    image.save(path)


def setup(manager, root):
    for directory in ("Desktop", "Downloads", "Documents", "Photos", "Music", "Videos", "Programs"):
        manager.create("/" + directory, directory=True)
    for name in ("Архитектура.md", "Заметки к сборке.txt", "Контрольные суммы.txt", "План.txt",
                 "Протокол испытаний.md", "Руководство.txt"):
        source = root / "Documents" / name
        source.write_text(("Проверка UniFA\n" + name + "\n") * 7, encoding="utf-8")
    for index, (name, palette) in enumerate((
        ("Север", ("#7086b5", "#e7b6b1", "#505a7e", "#353f55")),
        ("На рассвете", ("#855d89", "#eab49c", "#745469", "#3c4964")),
        ("Над рекой", ("#7ea2ae", "#debc99", "#5a7a78", "#394a62")),
        ("Белый мыс", ("#648d9b", "#d9d4b8", "#648580", "#3a6664")),
        ("Поздний август", ("#8d8d85", "#d4baa0", "#65827c", "#535952")),
        ("Дальний берег", ("#6786ad", "#eac4d3", "#5b617d", "#424761")),
        ("Между холмами", ("#697b97", "#c1a8af", "#6a7470", "#3b4e56")),
        ("Тёплый вечер", ("#b8777c", "#e7c2a8", "#92697a", "#56405e")),
    )):
        landscape(root / "Photos" / (name + ".png"), palette, index)
    manager.set_metadata("/Documents/Архитектура.md", ["проект", "документация"], "red", True)
    manager.set_metadata("/Photos", [], "blue", True)
    manager.opened("/Documents/План.txt")
    manager.opened("/Documents/Протокол испытаний.md")
    manager.save_workspace("Проект Iommu", ["/Documents", "/Photos"])
    manager.create("/Downloads/Черновик.txt")
    manager.trash("/Downloads/Черновик.txt")


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as working:
        base = Path(working)
        root = base / "root"
        root.mkdir(mode=0o700)
        with FileManager(root, state=base / "state") as manager:
            setup(manager, root)
            app = Application(manager)
            app.register()
            app.activate()
            window = app.get_windows()[0]
            try:
                wait(lambda: len(window.tab().entries) == 4)
                capture(window, output / "01-home-light.png")
                window.go("computer")
                wait(lambda: len(window.tab().entries) == 1)
                capture(window, output / "02-computer.png")
                window.go("/Photos")
                wait(lambda: len(window.tab().list) == 8 and window.tab().list[7][6] is not None)
                capture(window, output / "03-gallery-light.png")
                window.new_tab()
                window.go("/Documents")
                window.settings["view"] = "list"
                window.settings["theme"] = "dark"
                window.apply_theme()
                window.refresh()
                wait(lambda: len(window.tab().entries) == 6 and
                     window.tab().stack.get_visible_child_name() == "list")
                window.tab().tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
                window.toggle_inspector()
                wait()
                capture(window, output / "04-properties-dark.png")
                window.settings["theme"] = "contrast"
                window.apply_theme()
                wait()
                capture(window, output / "05-high-contrast.png")
                window.settings["theme"] = "light"
                window.apply_theme()
                window.toggle_inspector()

                dialog_error = []

                def capture_dialog():
                    candidates = [child for child in Gtk.Window.list_toplevels()
                                  if isinstance(child, Gtk.Dialog) and child.get_visible()]
                    if not candidates:
                        return True
                    try:
                        capture(candidates[0], output / "06-settings.png")
                    except RuntimeError as error:
                        dialog_error.append(error)
                    finally:
                        candidates[0].response(Gtk.ResponseType.CANCEL)
                    return False

                GLib.timeout_add(850, capture_dialog)
                window.settings_dialog()
                if dialog_error:
                    raise dialog_error[0]
                window.go("jobs")
                wait(lambda: len(window.tab().entries) > 6)
                capture(window, output / "07-operations.png")
                window.go("trash")
                wait(lambda: len(window.tab().entries) == 1)
                capture(window, output / "08-trash.png")
                window.address.set_text("/System")
                window.address.emit("activate")
                wait(lambda: "запрещён" in window.status.get_text())
                capture(window, output / "09-access-denied.png")
            finally:
                window.destroy()
                app.pool.shutdown(wait=True, cancel_futures=True)
                app.thumbnails.shutdown(wait=True, cancel_futures=True)
            from unifa.reserve import Reserve, graphical
            reserve = graphical(Reserve(manager), start=False)
            try:
                reserve.update()
                x, y = reserve.winfo_rootx(), reserve.winfo_rooty()
                width, height = reserve.winfo_width(), reserve.winfo_height()
                ImageGrab.grab(bbox=(x, y, x + width, y + height)).save(output / "10-reserve.png")
            finally:
                reserve.destroy()


if __name__ == "__main__":
    main()
