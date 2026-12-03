"""Native GTK shell for currently implemented operations."""

import json
from pathlib import Path
import threading
import zipfile

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from . import DISPLAY_VERSION
from .core import FormatError, catalog, digest, inspect_file, read_payload, save_payload

TEXT_LIMIT = 8 * 1024 * 1024
ERRORS = (OSError, ValueError, KeyError, zipfile.BadZipFile, RuntimeError)


class Document(Gtk.Box):
    def __init__(self, path):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.path = Path(path).absolute()
        self.original_digest = digest(self.path)
        self.dirty = False
        self.buffer = None
        self.info = inspect_file(self.path)
        self.title = Gtk.Label(label=self.path.name)
        self.tab_title = Gtk.Box(spacing=6)
        icon_name = catalog()[self.info["category"]].get("icon", "formats-txt")
        icon_path = Path(__file__).with_name("icons") / (icon_name + ".svg")
        if icon_path.exists():
            self.tab_title.pack_start(Gtk.Image.new_from_pixbuf(
                GdkPixbuf.Pixbuf.new_from_file_at_scale(str(icon_path), 18, 18, True)), False, False, 0)
        self.tab_title.pack_start(self.title, True, True, 0)
        self.tab_title.show_all()
        self.status = Gtk.Label(xalign=0)
        self.pack_start(self.status, False, False, 0)
        self.tools = Gtk.Box(spacing=8)
        self.pack_start(self.tools, False, False, 0)
        properties = Gtk.Button(label="Свойства")
        properties.connect("clicked", self.show_properties)
        self.tools.pack_end(properties, False, False, 0)
        self.status.set_text(catalog()[self.info["category"]]["module"] + " · " + self.info["content"])
        self.show_content()

    def show_content(self):
        data, info = read_payload(self.path, TEXT_LIMIT)
        try:
            text = data.decode("utf-8")
            is_text = b"\0" not in data
        except UnicodeDecodeError:
            is_text = False
        if is_text:
            view = Gtk.TextView(monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
            self.buffer = view.get_buffer()
            self.buffer.set_text(text)
            self.buffer.connect("changed", self.changed)
            self.editor = view
            native_newer = info.get("manifest", {}).get("newer_schema", False)
            edit = Gtk.ToggleButton(label="Редактирование")
            edit.set_sensitive(not native_newer)
            edit.connect("toggled", lambda button: view.set_editable(button.get_active()))
            view.set_editable(False)
            self.tools.pack_start(edit, False, False, 0)
            self.save_button = Gtk.Button(label="Сохранить")
            self.save_button.set_sensitive(False)
            self.save_button.connect("clicked", self.save)
            self.tools.pack_start(self.save_button, False, False, 0)
            self.add_scrolled(view)
            return
        if info["content"] in {"png", "jpeg"} or info["category"] == "art":
            loader = GdkPixbuf.PixbufLoader()
            loader.set_size(1000, 700)
            loader.write(data)
            loader.close()
            pixbuf = loader.get_pixbuf()
            if pixbuf is None:
                raise FormatError("Формат изображения пока не поддержан")
            image = Gtk.Image.new_from_pixbuf(pixbuf)
            self.add_scrolled(image)
            self.status.set_text("FImage · просмотр · изображение вписано в область 1000 × 700")
            return
        # A bounded byte preview provides access to an unsupported format.
        preview = data[:65536]
        lines = []
        for offset in range(0, len(preview), 16):
            block = preview[offset:offset + 16]
            printable = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in block)
            lines.append(f"{offset:08x}  {block.hex(' '):47}  {printable}")
        view = Gtk.TextView(monospace=True, editable=False)
        view.get_buffer().set_text("\n".join(lines))
        self.status.set_text("Просмотр байтов · первые 64 КиБ · редактор этого формата ещё разрабатывается")
        self.add_scrolled(view)

    def add_scrolled(self, widget):
        scroll = Gtk.ScrolledWindow()
        scroll.add(widget)
        self.pack_start(scroll, True, True, 0)

    def changed(self, buffer):
        self.dirty = True
        self.title.set_text(self.path.name + " •")
        self.save_button.set_sensitive(True)

    def save(self, button):
        start, end = self.buffer.get_bounds()
        data = self.buffer.get_text(start, end, True).encode("utf-8")
        try:
            save_payload(self.path, data, self.original_digest)
            self.original_digest = digest(self.path)
            self.dirty = False
            self.title.set_text(self.path.name)
            button.set_sensitive(False)
            self.status.set_text("Сохранено")
        except ERRORS as error:
            message(self.get_toplevel(), str(error))

    def show_properties(self, button):
        details = dict(self.info)
        details["path"] = str(self.path)
        details["sha256_at_open"] = self.original_digest
        message(self.get_toplevel(), json.dumps(details, ensure_ascii=False, indent=2))


def message(parent, text):
    dialog = Gtk.MessageDialog(transient_for=parent, modal=True,
                               message_type=Gtk.MessageType.INFO,
                               buttons=Gtk.ButtonsType.CLOSE, text=text)
    dialog.run()
    dialog.destroy()


class Window(Gtk.ApplicationWindow):
    def __init__(self, application):
        super().__init__(application=application, title="UniFA · " + DISPLAY_VERSION)
        self.set_default_size(1100, 760)
        self.connect("delete-event", self.before_close)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)
        self.add(layout)
        toolbar = Gtk.Box(spacing=8)
        layout.pack_start(toolbar, False, False, 0)
        opener = Gtk.Button(label="Открыть файл")
        opener.connect("clicked", self.choose_file)
        toolbar.pack_start(opener, False, False, 0)
        integration = Gtk.Button(label="Регистрация форматов")
        integration.connect("clicked", self.configure_integration)
        toolbar.pack_start(integration, False, False, 0)
        self.update_button = Gtk.Button(label="Проверить и обновить")
        self.update_button.connect("clicked", self.check_updates)
        toolbar.pack_end(self.update_button, False, False, 0)
        self.notebook = Gtk.Notebook(scrollable=True)
        layout.pack_start(self.notebook, True, True, 0)
        welcome = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, valign=Gtk.Align.CENTER)
        welcome.pack_start(Gtk.Label(label="UniFA", name="welcome-title"), False, False, 0)
        welcome.pack_start(Gtk.Label(label="Откройте или перетащите файл"), False, False, 0)
        welcome.pack_start(Gtk.Label(label=DISPLAY_VERSION + " · Linux · MIT"), False, False, 0)
        self.notebook.append_page(welcome, Gtk.Label(label="Главная"))
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.connect("drag-data-received", self.drop_files)

    def before_close(self, window, event):
        dirty = any(getattr(self.notebook.get_nth_page(index), "dirty", False)
                    for index in range(self.notebook.get_n_pages()))
        if not dirty:
            return False
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   buttons=Gtk.ButtonsType.YES_NO,
                                   text="Закрыть окно и потерять несохранённые изменения?")
        response = dialog.run()
        dialog.destroy()
        return response != Gtk.ResponseType.YES

    def choose_file(self, button):
        chooser = Gtk.FileChooserDialog(title="Открыть файл", transient_for=self,
                                        action=Gtk.FileChooserAction.OPEN)
        chooser.add_buttons("Отмена", Gtk.ResponseType.CANCEL, "Открыть", Gtk.ResponseType.OK)
        if chooser.run() == Gtk.ResponseType.OK:
            self.open_file(chooser.get_filename())
        chooser.destroy()

    def open_file(self, path):
        path = Path(path).absolute()
        for index in range(self.notebook.get_n_pages()):
            page = self.notebook.get_nth_page(index)
            if getattr(page, "path", None) == path and not page.dirty:
                self.notebook.set_current_page(index)
                return
        try:
            document = Document(path)
            index = self.notebook.append_page(document, document.tab_title)
            document.show_all()
            self.notebook.set_current_page(index)
        except ERRORS + (GLib.Error,) as error:
            message(self, str(error))

    def drop_files(self, widget, context, x, y, selection, info, time):
        for uri in selection.get_uris():
            path = Gio.File.new_for_uri(uri).get_path()
            if path:
                self.open_file(path)
        Gtk.drag_finish(context, True, False, time)

    def check_updates(self, button):
        from .updates import install_release, latest_release
        button.set_sensitive(False)

        def check():
            try:
                result = latest_release()
                text = "Установлена актуальная версия" if result is None else install_release(result)
            except ERRORS as error:
                text = "Не удалось проверить обновления\n" + str(error)
            GLib.idle_add(finish, text)

        def finish(text):
            button.set_sensitive(True)
            message(self, text)

        threading.Thread(target=check, daemon=True).start()

    def configure_integration(self, button):
        from .integration import disable, enable, locations
        enabled = locations()[1].exists()
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   buttons=Gtk.ButtonsType.OK_CANCEL,
                                   text="Отключить регистрацию UniFA?" if enabled else
                                   "Добавить UniFA в меню приложений и зарегистрировать её контейнеры?")
        response = dialog.run()
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            try:
                result = disable() if enabled else enable()
                message(self, result)
            except ERRORS as error:
                message(self, str(error))


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.Ketsuneban.UniFA",
                         flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            window = Window(self)
        window.show_all()
        window.present()

    def do_open(self, files, count, hint):
        self.do_activate()
        for file in files:
            path = file.get_path()
            if path:
                self.get_active_window().open_file(path)


def main(paths=None):
    return Application().run(["unifa"] + list(paths or []))
