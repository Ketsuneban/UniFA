"""Standalone GTK file browser. Operations run outside the GTK event loop."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
from pathlib import PurePosixPath
import threading
import zipfile

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from . import formats
from .files import Cancelled
from .local import components, join
from .thumbnails import thumbnail

CSS = """
.unifa headerbar, .unifa .toolbar, .unifa notebook stack,
.unifa notebook header, .unifa notebook tab, .unifa scrolledwindow {
  border-radius: 0; background-image: none; box-shadow: none;
}
.unifa button, .unifa entry {
  border-radius: 4px; background-image: none; box-shadow: none;
}
.unifa .toolbar { padding: 6px 12px; }
.unifa .sidebar { padding: 12px; }
.unifa .sidebar button { border: 0; box-shadow: none; background: transparent; padding: 7px; }
.unifa .sidebar button:hover { background: alpha(currentColor, 0.10); }
.unifa .selected, .unifa treeview:selected, .unifa iconview:selected {
  background: #ad172e; color: white;
}
.unifa button:focus, .unifa entry:focus { outline-color: #cc3048; }
.unifa .status { padding: 6px 12px; }
.unifa .inspector { padding: 16px; }
.unifa.contrast { background: #111; color: #fff; }
.unifa.contrast entry, .unifa.contrast button, .unifa.contrast treeview,
.unifa.contrast iconview, .unifa.contrast label { color: #fff; background: #111; }
.unifa.contrast treeview:selected, .unifa.contrast iconview:selected {
  color: #fff; background: #ad172e;
}
"""
SPECIAL = {
    "photos": "Фотографии", "pictures": "Фотографии", "фотографии": "Фотографии",
    "изображения": "Фотографии", "videos": "Видео", "видео": "Видео",
    "documents": "Документы", "документы": "Документы",
    "music": "Музыка", "музыка": "Музыка",
}
PLACES = (
    ("Рабочий стол", "Desktop", "Рабочий стол"), ("Загрузки", "Downloads", "Загрузки"),
    ("Документы", "Documents", "Документы"), ("Фотографии", "Pictures", "Фотографии", "Photos", "Изображения"),
    ("Музыка", "Music", "Музыка"), ("Видео", "Videos", "Видео"), ("Программы", "Programs", "Программы"),
)
ICONS = {"fold": "folder-symbolic", "art": "image-x-generic-symbolic",
         "lyr": "audio-x-generic-symbolic", "vid": "video-x-generic-symbolic",
         "pak": "package-x-generic-symbolic", "txt": "text-x-generic-symbolic",
         "pres": "x-office-presentation-symbolic", "run": "application-x-executable-symbolic"}
COLORS = {"red": "Красный", "orange": "Оранжевый", "green": "Зелёный",
          "blue": "Синий", "purple": "Фиолетовый"}
KINDS = {"fold": "Каталог", "art": "Изображение", "lyr": "Аудио", "vid": "Видео",
         "pak": "Архив", "txt": "Документ", "app": "Установщик", "tim": "Файл"}
ERRORS = (OSError, ValueError, RuntimeError, zipfile.BadZipFile)
VIRTUAL = {"home": "Главная", "computer": "Компьютер", "trash": "Корзина", "jobs": "Операции"}


def human_size(value):
    size = float(value)
    for unit in ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ", "ПиБ"):
        if size < 1024 or unit == "ПиБ":
            return f"{size:.1f} {unit}" if unit != "Б" else f"{value} Б"
        size /= 1024


def timestamp(ns):
    try:
        return datetime.fromtimestamp(ns / 1e9).strftime("%d.%m.%Y %H:%M")
    except (OSError, OverflowError, ValueError):
        return "—"


def button(text, callback, icon=None):
    control = Gtk.Button(label=text) if icon is None else Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    control.get_accessible().set_name(text)
    if icon:
        control.set_tooltip_text(text)
    control.connect("clicked", lambda *_: callback())
    return control


class Tab(Gtk.Box):
    def __init__(self, path):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.path = path
        self.history = [path]
        self.position = 0
        self.query = ""
        self.recursive = True
        self.filters = {}
        self.generation = 0
        self.cancel = threading.Event()
        self.entries = []
        self.list = Gtk.ListStore(int, str, str, str, str, str, GdkPixbuf.Pixbuf)
        self.rows_drawn = 0
        self.tree = Gtk.TreeView(model=self.list, headers_visible=True)
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        name = Gtk.TreeViewColumn("Имя")
        icon = Gtk.CellRendererPixbuf()
        name.pack_start(icon, False)
        name.add_attribute(icon, "icon-name", 1)
        title = Gtk.CellRendererText(ellipsize=3)
        name.pack_start(title, True)
        name.add_attribute(title, "text", 2)
        name.set_expand(True)
        self.tree.append_column(name)
        for label, index in (("Тип", 3), ("Размер", 4), ("Изменён", 5)):
            col = Gtk.TreeViewColumn(label, Gtk.CellRendererText(), text=index)
            col.set_resizable(True)
            self.tree.append_column(col)
        self.location_column = Gtk.TreeViewColumn("Расположение", Gtk.CellRendererText(ellipsize=3))
        self.location_column.set_cell_data_func(
            self.location_column.get_cells()[0], self.result_location)
        self.location_column.set_min_width(95)
        self.tree.append_column(self.location_column)
        self.gallery = Gtk.IconView.new_with_model(self.list)
        self.gallery.set_selection_mode(Gtk.SelectionMode.MULTIPLE)
        image = Gtk.CellRendererPixbuf(stock_size=Gtk.IconSize.DIALOG)
        self.gallery.pack_start(image, False)
        self.gallery.set_cell_data_func(image, self.gallery_icon)
        caption = Gtk.CellRendererText(wrap_width=104, ellipsize=3, alignment=1)
        caption.set_property("xalign", .5)
        self.gallery.pack_start(caption, True)
        self.gallery.add_attribute(caption, "text", 2)
        self.stack = Gtk.Stack()
        self.pack_start(self.stack, True, True, 0)
        for name, view in (("list", self.tree), ("gallery", self.gallery)):
            scroll = Gtk.ScrolledWindow()
            scroll.add(view)
            self.stack.add_named(scroll, name)
        self.more = button("Показать ещё", self.render_page)
        self.more.set_no_show_all(True)
        self.pack_start(self.more, False, False, 0)
        self.tree.connect("row-activated", lambda _, row, __: self.activate(row))
        self.gallery.connect("item-activated", lambda _, row: self.activate(row))
        self.tree.get_selection().connect("changed", self.selection)
        self.gallery.connect("selection-changed", self.selection)
        for view in (self.tree, self.gallery):
            view.connect("button-press-event", self.menu)

    def result_location(self, _column, renderer, model, item, _data=None):
        entry = self.entries[model[item][0]]
        renderer.set_property("text", formats.safe_label(str(PurePosixPath(entry["path"]).parent)))

    @staticmethod
    def gallery_icon(_layout, renderer, model, item):
        pixbuf = model[item][6]
        if pixbuf is None:
            renderer.set_property("pixbuf", None)
            renderer.set_property("icon-name", model[item][1])
        else:
            renderer.set_property("icon-name", None)
            renderer.set_property("pixbuf", pixbuf)

    def activate(self, row):
        index = self.list[row][0]
        self.get_toplevel().open_entry(self.entries[index])

    def selection(self, *_):
        window = self.get_toplevel()
        if isinstance(window, Window):
            window.update_selection()

    def menu(self, view, event):
        window = self.get_toplevel()
        if event.button != 3 or not isinstance(window, Window):
            return False
        return window.context_menu(self, view, event)

    def selected(self):
        if self.stack.get_visible_child_name() == "gallery":
            paths = self.gallery.get_selected_items()
        else:
            _, paths = self.tree.get_selection().get_selected_rows()
        return [self.entries[self.list[path][0]] for path in paths]

    def render(self, entries, settings):
        self.list.clear()
        self.entries = entries
        self.rows_drawn = 0
        self.render_settings = settings
        virtual = self.path in VIRTUAL
        searching = bool(self.query or self.filters)
        self.location_column.set_visible(searching)
        name = PurePosixPath(self.path).name.casefold()
        gallery = not virtual and not searching and (settings["view"] == "gallery" or
                                   settings["view"] == "auto" and name in SPECIAL)
        self.stack.set_visible_child_name("gallery" if gallery else "list")
        self.gallery.set_item_width(max(132, settings["icon_size"] * 2 + 25))
        self.render_page()

    def render_page(self):
        stop = min(self.rows_drawn + 300, len(self.entries))
        gallery = self.stack.get_visible_child_name() == "gallery"
        thumbnails = 0
        for index in range(self.rows_drawn, stop):
            entry = self.entries[index]
            folder = entry["kind"] == "folder"
            kind = formats.category(entry["name"], folder)
            label = entry.get("label") or formats.display_name(entry["name"], self.render_settings["extensions"], folder)
            self.list.append((index, ICONS.get(kind, "text-x-generic-symbolic"), label,
                              entry.get("type") or KINDS.get(kind, kind.upper()),
                              "" if folder or "size" not in entry else human_size(entry["size"]),
                              timestamp(entry["modified_ns"]) if "modified_ns" in entry else "", None))
            if gallery and kind == "art" and thumbnails < 30:
                self.request_thumbnail(entry, index)
                thumbnails += 1
        self.rows_drawn = stop
        self.more.set_visible(stop < len(self.entries))

    def request_thumbnail(self, entry, index):
        window = self.get_toplevel()
        if not isinstance(window, Window):
            return
        path, generation, cancel = entry["path"], self.generation, self.cancel
        edge = max(112, self.render_settings["icon_size"] * 2)
        manager = window.manager

        def read():
            if cancel.is_set():
                return None
            before = manager.root.stat(path)
            if any(before[key] != entry[key] for key in ("id", "modified_ns", "size")):
                return None
            return thumbnail(manager.root, path, edge)

        def publish(result, _error):
            if result and self.generation == generation and not cancel.is_set() and index < len(self.list):
                width, height, data = result
                self.list[index][6] = GdkPixbuf.Pixbuf.new_from_bytes(
                    GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, width, height, width * 3)

        window.application.submit(read, publish, pool=window.application.thumbnails)


class Window(Gtk.ApplicationWindow):
    def __init__(self, application, start):
        super().__init__(application=application, title="UniFA")
        self.application = application
        self.manager = application.manager
        self.settings = self.manager.settings()
        self.working = False
        self.cancel_job = None
        self.get_style_context().add_class("unifa")
        self.set_default_size(self.settings["width"], self.settings["height"])
        self.connect("delete-event", self.closing)
        self.bar = Gtk.HeaderBar(show_close_button=True, title="UniFA")
        self.set_titlebar(self.bar)
        self.bar.pack_start(button("Боковая панель", self.toggle_sidebar, "sidebar-show-symbolic"))
        self.bar.pack_end(button("Настройки", self.settings_dialog, "emblem-system-symbolic"))
        self.bar.pack_end(button("Операции", lambda: self.go("jobs"), "view-task-symbolic"))
        self.bar.pack_end(button("Новое окно", lambda: self.application.window(self.tab().path), "window-new-symbolic"))

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(shell)
        navigation = Gtk.Box(spacing=6)
        navigation.get_style_context().add_class("toolbar")
        shell.pack_start(navigation, False, False, 0)
        for name, icon, action in (
                ("Назад", "go-previous-symbolic", lambda: self.history(-1)),
                ("Вперёд", "go-next-symbolic", lambda: self.history(1)),
                ("Вверх", "go-up-symbolic", self.up),
                ("Обновить", "view-refresh-symbolic", self.refresh)):
            navigation.pack_start(button(name, action, icon), False, False, 0)
        self.address = Gtk.Entry(placeholder_text="Путь")
        self.address.connect("activate", lambda entry: self.address_go(entry.get_text()))
        navigation.pack_start(self.address, True, True, 0)
        self.search = Gtk.SearchEntry(placeholder_text="Поиск по имени")
        self.search.set_width_chars(21)
        self.search.connect("activate", lambda entry: self.find(entry.get_text()))
        self.search.connect("stop-search", self.stop_search)
        navigation.pack_start(self.search, False, False, 0)
        scope_button = Gtk.MenuButton(tooltip_text="Область поиска")
        scope_button.add(Gtk.Image.new_from_icon_name("edit-find-symbolic", Gtk.IconSize.BUTTON))
        scope = Gtk.Menu()
        for label, recursive in (("Текущая папка", False), ("Папка и подпапки", True), ("Весь доступный корень", None)):
            item = Gtk.MenuItem(label=label)
            item.connect("activate", lambda _, recursive=recursive: self.set_scope(recursive))
            scope.append(item)
        item = Gtk.MenuItem(label="Фильтры поиска…")
        item.connect("activate", lambda *_: self.search_filters())
        scope.append(item)
        scope.show_all()
        scope_button.set_popup(scope)
        navigation.pack_start(scope_button, False, False, 0)
        self.breadcrumbs = Gtk.Box(spacing=3)
        self.breadcrumbs.get_style_context().add_class("toolbar")
        shell.pack_start(self.breadcrumbs, False, False, 0)

        pane = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        pane.set_position(208)
        shell.pack_start(pane, True, True, 0)
        self.sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.sidebar.get_style_context().add_class("sidebar")
        self.side_scroll = Gtk.ScrolledWindow()
        self.side_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.side_scroll.add(self.sidebar)
        pane.pack1(self.side_scroll, resize=False, shrink=False)
        self.build_sidebar()

        main_pane = Gtk.Paned.new(Gtk.Orientation.HORIZONTAL)
        pane.pack2(main_pane, resize=True, shrink=False)
        area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        main_pane.pack1(area, resize=True, shrink=False)
        self.notebook = Gtk.Notebook(scrollable=True, group_name="unifa-tabs")
        add_tab = button("Новая вкладка", self.new_tab, "tab-new-symbolic")
        self.notebook.set_action_widget(add_tab, Gtk.PackType.END)
        add_tab.show()
        self.notebook.connect("switch-page", self.switched)
        self.notebook.connect("page-added", self.tab_added)
        self.notebook.connect("page-removed", self.tab_removed)
        self.notebook.connect("create-window", self.detach_tab)
        area.pack_start(self.notebook, True, True, 0)

        toolbar = Gtk.Box(spacing=5)
        toolbar.get_style_context().add_class("toolbar")
        area.pack_end(toolbar, False, False, 0)
        self.actions = {}
        for label, callback, icon in (
                ("Создать папку", lambda: self.create(True), None),
                ("Создать файл", lambda: self.create(False), None),
                ("Копировать", lambda: self.clipboard(False), "edit-copy-symbolic"),
                ("Вырезать", lambda: self.clipboard(True), "edit-cut-symbolic"),
                ("Вставить", self.paste, "edit-paste-symbolic"),
                ("Переименовать", self.rename, "document-edit-symbolic"),
                ("В корзину", self.trash, "user-trash-symbolic"),
                ("Отменить операцию", self.stop_job, "process-stop-symbolic"),
                ("Свойства", self.toggle_inspector, "document-properties-symbolic")):
            control = button(label, callback, icon)
            self.actions[label] = control
            toolbar.pack_start(control, False, False, 0)
        self.inspector = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.inspector.get_style_context().add_class("inspector")
        self.inspector.set_size_request(230, -1)
        self.inspect_title = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.inspect_text = Gtk.Label(xalign=0, yalign=0, wrap=True, selectable=True)
        self.inspector.pack_start(self.inspect_title, False, False, 0)
        self.inspector.pack_start(self.inspect_text, False, False, 0)
        self.inspect_tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self.inspector.pack_start(self.inspect_tools, False, False, 0)
        main_pane.pack2(self.inspector, resize=False, shrink=False)
        self.status = Gtk.Label(xalign=0, ellipsize=3)
        self.status.get_style_context().add_class("status")
        shell.pack_end(self.status, False, False, 0)
        self.connect("key-press-event", self.keyboard)

        self.add_tab(start)
        self.show_all()
        self.inspector.hide()
        self.side_scroll.set_visible(self.settings["sidebar"])
        self.apply_theme()
        self.status.set_text("Загрузка…")

    def build_sidebar(self):
        for item in self.sidebar.get_children():
            item.destroy()
        places = [("Главная", "home"), ("Компьютер", "computer"), ("Личный каталог", "/")]
        for label, *names in PLACES:
            for name in names:
                try:
                    entry = self.manager.root.stat("/" + name)
                except OSError:
                    continue
                if entry["kind"] == "folder":
                    places.append((label, entry["path"]))
                    break
        places.append(("Корзина", "trash"))
        for label, target in places:
            control = button(label, lambda target=target: self.go(target))
            control.set_halign(Gtk.Align.FILL)
            control.get_child().set_xalign(0)
            self.sidebar.pack_start(control, False, False, 0)
        self.sidebar.pack_start(Gtk.Separator(), False, False, 7)
        self.sidebar.pack_start(button("Сохранить вкладки…", self.save_workspace), False, False, 0)
        for name, paths in self.manager.workspaces().items():
            self.sidebar.pack_start(button(name, lambda paths=paths: self.open_workspace(paths)), False, False, 0)
        self.sidebar.show_all()

    def tab(self):
        return self.notebook.get_nth_page(self.notebook.get_current_page())

    def tab_added(self, _, tab, _index):
        self.notebook.set_tab_reorderable(tab, True)
        self.notebook.set_tab_detachable(tab, True)

    def tab_removed(self, *_):
        if self.notebook.get_n_pages() == 0:
            GLib.idle_add(self.close_if_empty)

    def close_if_empty(self):
        if self.notebook.get_n_pages() == 0:
            self.close()
        return False

    def detach_tab(self, *_):
        window = self.application.window("home")
        blank = window.tab()
        GLib.idle_add(lambda: window.remove_tab(blank))
        return window.notebook

    def remove_tab(self, tab):
        tab.cancel.set()
        index = self.notebook.page_num(tab)
        if index >= 0:
            self.notebook.remove_page(index)
        return False

    def add_tab(self, path):
        tab = Tab(path)
        label = Gtk.Box(spacing=6)
        tab.caption = Gtk.Label(label=self.title_for(path), width_chars=12, max_width_chars=22, ellipsize=3)
        label.pack_start(tab.caption, True, True, 0)
        label.pack_end(button("Закрыть вкладку", lambda: tab.get_toplevel().remove_tab(tab),
                              "window-close-symbolic"), False, False, 0)
        label.show_all()
        tab.show_all()
        index = self.notebook.append_page(tab, label)
        self.notebook.set_current_page(index)
        if self.notebook.get_n_pages() == 1:
            self.switched(self.notebook, tab, 0)
        return tab

    def new_tab(self):
        self.add_tab(self.tab().path if self.tab() else "home")

    @staticmethod
    def title_for(path):
        return VIRTUAL.get(path) or SPECIAL.get(PurePosixPath(path).name.casefold()) or (
            formats.safe_label(PurePosixPath(path).name) if path != "/" else "Личный каталог")

    def switched(self, _notebook, tab, _index):
        if hasattr(self, "status"):
            self.sync_navigation(tab)
            self.load(tab)

    def sync_navigation(self, tab):
        title = self.title_for(tab.path)
        self.bar.set_subtitle(title[:50])
        self.address.set_text(formats.safe_label(tab.path) if tab.path not in VIRTUAL else title)
        self.search.set_text(tab.query)
        for child in self.breadcrumbs.get_children():
            child.destroy()
        if tab.path.startswith("/"):
            self.breadcrumbs.pack_start(button("Личный каталог", lambda: self.go("/")), False, False, 0)
            parts = components(tab.path)
            start = max(0, len(parts) - 5)
            if start:
                self.breadcrumbs.pack_start(Gtk.Label(label="…"), False, False, 0)
            for index in range(start, len(parts)):
                path = "/" + "/".join(parts[:index + 1])
                self.breadcrumbs.pack_start(button(formats.safe_label(parts[index]), lambda path=path: self.go(path)),
                                            False, False, 0)
        else:
            self.breadcrumbs.pack_start(Gtk.Label(label=title, xalign=0), False, False, 0)
        self.breadcrumbs.show_all()

    def address_go(self, path):
        try:
            components(path)
        except (ValueError, OSError) as error:
            self.status.set_text(str(error))
        else:
            self.go(path)

    def go(self, path):
        tab = self.tab()
        if tab.path == path and not tab.query and not tab.filters:
            self.refresh()
            return
        tab.history[tab.position + 1:] = [path]
        tab.position += 1
        self.visit(tab, path)

    def visit(self, tab, path):
        tab.path, tab.query, tab.filters = path, "", {}
        tab.caption.set_text(self.title_for(path))
        self.sync_navigation(tab)
        self.load(tab)

    def history(self, step):
        tab = self.tab()
        index = tab.position + step
        if 0 <= index < len(tab.history):
            tab.position = index
            self.visit(tab, tab.history[index])

    def up(self):
        path = self.tab().path
        if path.startswith("/") and path != "/":
            self.go(str(PurePosixPath(path).parent))

    def find(self, query):
        tab = self.tab()
        if tab.path in VIRTUAL and query:
            self.go("/")
            tab = self.tab()
            self.search.set_text(query)
        tab.query = query
        self.load(tab)

    def stop_search(self, *_):
        self.tab().filters = {}
        self.find("")

    def search_filters(self):
        tab = self.tab()
        search_text = self.search.get_text()
        if tab.path in VIRTUAL:
            self.go("/")
            self.search.set_text(search_text)
        dialog = Gtk.Dialog(title="Фильтры поиска", transient_for=self, modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Найти", Gtk.ResponseType.OK)
        rows = Gtk.Grid(row_spacing=10, column_spacing=18, margin=18)
        fields = {}
        for index, (key, label) in enumerate((
                ("extension", "Расширение"), ("category", "Тип"), ("tag", "Тег"),
                ("color", "Цвет метки"), ("min_bytes", "Минимум (байт)"), ("max_bytes", "Максимум (байт)"),
                ("modified_after_ns", "Изменён после (ГГГГ-ММ-ДД)"),
                ("modified_before_ns", "Изменён до (ГГГГ-ММ-ДД)"))):
            if key in {"category", "color"}:
                field = Gtk.ComboBoxText()
                field.append("", "Все")
                candidates = ({name: KINDS.get(name, name.upper()) for name in formats.TYPES}
                              if key == "category" else COLORS)
                for value, name in candidates.items():
                    field.append(value, name)
                field.set_active_id(tab.filters.get(key, ""))
                reader = field.get_active_id
            else:
                value = tab.filters.get(key, "")
                if value and key.startswith("modified_"):
                    value = datetime.fromtimestamp(value / 1e9).date().isoformat()
                field = Gtk.Entry(text=str(value), hexpand=True)
                reader = field.get_text
            fields[key] = reader
            field.get_accessible().set_name(label)
            rows.attach(Gtk.Label(label=label, xalign=0), 0, index, 1, 1)
            rows.attach(field, 1, index, 1, 1)
        dialog.get_content_area().add(rows)
        dialog.show_all()
        accepted = dialog.run() == Gtk.ResponseType.OK
        raw = {key: (reader() or "").strip() for key, reader in fields.items()}
        dialog.destroy()
        if not accepted:
            return
        filters = {key: value for key, value in raw.items() if value}
        try:
            for key, value in filters.items():
                if key in {"min_bytes", "max_bytes"}:
                    filters[key] = int(value)
                if key.startswith("modified_"):
                    filters[key] = int(datetime.strptime(value, "%Y-%m-%d").timestamp()) * 10 ** 9
        except ValueError:
            self.notify("Проверьте значения полей даты и размера")
            return
        tab.filters = filters
        self.find(search_text)

    def set_scope(self, recursive):
        query = self.search.get_text()
        if recursive is None:
            self.go("/")
        self.tab().recursive = recursive is not False
        if query or self.tab().filters:
            self.search.set_text(query)
            self.find(query)

    def refresh(self):
        if self.tab():
            self.load(self.tab())

    def load(self, tab):
        tab.cancel.set()
        tab.cancel = threading.Event()
        tab.generation += 1
        generation = tab.generation
        self.status.set_text("Загрузка…")
        path, query, cancel = tab.path, tab.query, tab.cancel
        settings = self.settings.copy()
        recursive = tab.recursive
        filters = tab.filters.copy()
        manager = self.manager

        def read():
            if cancel.is_set():
                raise Cancelled("Просмотр отменён")
            if path == "home":
                rows = []
                for key, title in (("favorites", "Избранное"), ("recent", "Недавнее")):
                    for entry in manager.saved_locations(key):
                        rows.append(entry | {"type": title})
                return rows
            if path == "trash":
                return [{"path": row["path"], "name": PurePosixPath(row["path"]).name,
                         "kind": "trash", "type": "В корзине", "modified_ns": row["created"],
                         "trash_id": row["id"]} for row in manager.trash_items()]
            if path == "computer":
                info = os.fstatvfs(manager.root.fd)
                capacity = info.f_blocks * info.f_frsize
                available = info.f_bavail * info.f_frsize
                return [{"name": "Пользовательский том", "path": "/", "kind": "folder",
                         "type": f"Свободно {human_size(available)} из {human_size(capacity)}"}]
            if path == "jobs":
                return [{"kind": "job", "path": "", "name": row["source"] or row["destination"] or row["id"],
                         "type": row["operation"] + " · " + row["state"], "modified_ns": row["updated"]}
                        for row in manager.jobs()]
            if query or filters:
                return manager.search(path, query, recursive=recursive, filters=filters, cancel=cancel)
            return manager.list(path, sort=settings["sort"], cancel=cancel)

        def publish(result, error):
            window = tab.get_toplevel()
            if generation != tab.generation or not isinstance(window, Window):
                return
            if error:
                if isinstance(error, Cancelled):
                    return
                tab.render([], settings)
                window.status.set_text(str(error))
            else:
                tab.render(result, settings)
                if tab is window.tab():
                    window.update_selection()
                    if not result:
                        window.status.set_text({"home": "Избранное и недавние файлы появятся здесь",
                                                "trash": "Корзина пуста", "jobs": "Нет операций"}.get(
                                                    path, "Совпадений нет" if query or filters else "Папка пуста"))

        self.application.submit(read, publish)

    def update_selection(self):
        if not hasattr(self, "status") or not self.tab():
            return
        tab = self.tab()
        selected = tab.selected()
        local = tab.path.startswith("/")
        write = not self.manager.root.read_only and not self.working
        for label in ("Создать папку", "Создать файл", "Вставить"):
            self.actions[label].set_sensitive(local and write and
                                              (label != "Вставить" or bool(self.application.clipboard)))
        for label in ("Переименовать", "Вырезать", "В корзину", "Копировать", "Свойства"):
            self.actions[label].set_sensitive(bool(selected) and (local or tab.path == "home") and
                                              (write or label in {"Копировать", "Свойства"}))
        self.actions["Отменить операцию"].set_sensitive(self.working)
        self.actions["Переименовать"].set_sensitive(len(selected) == 1 and local and write)
        if not self.working:
            suffix = f"  ·  Выделено {len(selected)}  ·  {human_size(sum(e.get('size', 0) for e in selected if e['kind'] == 'file'))}" if selected else ""
            self.status.set_text(f"Объектов {len(tab.entries)}" + suffix)
        if self.inspector.get_visible():
            self.render_inspector(selected)

    def context_menu(self, tab, view, event):
        point = view.get_path_at_pos(int(event.x), int(event.y))
        if point:
            if view is tab.tree:
                selection = view.get_selection()
                if not selection.path_is_selected(point[0]):
                    selection.unselect_all()
                    selection.select_path(point[0])
            elif not view.path_is_selected(point):
                view.unselect_all()
                view.select_path(point)
        menu = Gtk.Menu()
        if tab.path == "trash" and tab.selected():
            item = Gtk.MenuItem(label="Восстановить")
            item.connect("activate", lambda *_: self.open_entry(tab.selected()[0]))
            menu.append(item)
        for label, action in (("Копировать", lambda: self.clipboard(False)), ("Вырезать", lambda: self.clipboard(True)),
                              ("Вставить", self.paste), ("Переименовать", self.rename),
                              ("В корзину", self.trash), ("Свойства", self.toggle_inspector)):
            item = Gtk.MenuItem(label=label, sensitive=self.actions[label].get_sensitive())
            item.connect("activate", lambda _, action=action: action())
            menu.append(item)
        selected = tab.selected()
        if tab.path == "home" and not self.manager.root.read_only:
            item = Gtk.MenuItem(label="Очистить недавние")
            item.connect("activate", lambda *_: self.run_job(lambda _: self.manager.clear_recent()))
            menu.append(item)
        if tab.path.startswith("/"):
            for label, action, enabled in (
                    ("Скопировать логический путь", lambda: self.copy_field("path"), len(selected) == 1),
                    ("Скопировать имя", lambda: self.copy_field("name"), len(selected) == 1),
                    ("Сравнить с каталогом…", self.compare_folder, True),
                    ("Собрать ZIP…", lambda: self.archive_action(True),
                     bool(selected) and not self.working and not self.manager.root.read_only),
                    ("Распаковать ZIP…", lambda: self.archive_action(False),
                     len(selected) == 1 and PurePosixPath(selected[0]["name"]).suffix.casefold() in
                     {".zip", ".pak"} and not self.working and not self.manager.root.read_only),
                    ("Пакетное переименование…", self.batch_dialog,
                     len(selected) >= 2 and not self.working and not self.manager.root.read_only)):
                item = Gtk.MenuItem(label=label, sensitive=enabled)
                item.connect("activate", lambda _, action=action: action())
                menu.append(item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def copy_field(self, field):
        selection = self.tab().selected()
        if len(selection) == 1:
            raw = selection[0][field]
            if any(0xD800 <= ord(char) <= 0xDFFF for char in raw):
                self.status.set_text("Имя содержит байты вне UTF-8")
                return
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(raw, -1)

    def compare_folder(self):
        left = self.tab().path
        right = self.ask("Логический путь второго каталога", "/")
        if right is None:
            return

        def result(data, error):
            if error:
                self.notify(str(error))
                return
            reasons = {"right_only": "Только справа", "left_only": "Только слева",
                       "different_type": "Другой тип", "different_size": "Другой размер",
                       "different_date": "Другая дата", "different_content": "Другое содержимое"}
            lines = [f"{reasons[x['difference']]}  ·  {formats.safe_label(x['name'])}" for x in data["items"]]
            self.text_dialog("Сравнение каталогов", "\n".join(lines) or "Различий нет")

        self.application.submit(lambda: self.manager.compare(left, right, verify=True), result)

    def archive_action(self, packing):
        tab = self.tab()
        selection = tab.selected()
        suggested = "Архив.zip" if packing else PurePosixPath(selection[0]["name"]).stem + " — распаковано"
        name = self.ask("Имя нового ZIP-архива" if packing else "Имя папки для распаковки", suggested)
        if name is None or not self.valid_name(name):
            return
        target = join(tab.path, name)
        if packing:
            self.run_job(lambda cancel: self.manager.pack_zip([item["path"] for item in selection], target, cancel))
        else:
            self.run_job(lambda cancel: self.manager.extract_zip(selection[0]["path"], target, cancel))

    def batch_dialog(self):
        selected = self.tab().selected()
        parents = {str(PurePosixPath(row["path"]).parent) for row in selected}
        if len(parents) != 1 or len(selected) < 2:
            self.notify("Выберите несколько объектов в одном каталоге")
            return
        directory = next(iter(parents))
        dialog = Gtk.Dialog(title="Пакетное переименование", transient_for=self, modal=True)
        dialog.set_default_size(620, 410)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Проверить", Gtk.ResponseType.OK)
        scroll = Gtk.ScrolledWindow()
        grid = Gtk.Grid(column_spacing=16, row_spacing=8, margin=12)
        scroll.add(grid)
        dialog.get_content_area().pack_start(scroll, True, True, 0)
        rows = []
        for index, row in enumerate(selected):
            old = row["name"]
            visible = formats.safe_label(old)
            entry = Gtk.Entry(text=visible, hexpand=True)
            grid.attach(Gtk.Label(label=visible, xalign=0, ellipsize=3, width_chars=28), 0, index, 1, 1)
            grid.attach(entry, 1, index, 1, 1)
            rows.append((old, visible, entry))
        dialog.show_all()
        ok = dialog.run() == Gtk.ResponseType.OK
        mappings = [[old, entry.get_text()] for old, visible, entry in rows if entry.get_text() != visible]
        dialog.destroy()
        if not ok or not mappings:
            return

        def result(records, error):
            if error:
                self.notify(str(error))
                return
            plan = "\n".join(f"{formats.safe_label(item['name'])} → {item['target']}" for item in records[:15])
            if len(records) > 15:
                plan += f"\nЕщё {len(records) - 15}"
            if self.confirm("Переименовать выбранные объекты?", plan):
                self.run_job(lambda cancel: self.manager.rename_batch(directory, mappings, cancel=cancel))

        self.application.submit(lambda: self.manager.plan_rename(directory, mappings), result)

    def open_entry(self, entry):
        if entry["kind"] == "folder":
            self.go(entry["path"])
        elif entry["kind"] == "trash" and not self.manager.root.read_only:
            self.run_job(lambda _: self.manager.restore(entry["trash_id"]))
        elif entry["kind"] == "file":
            self.show_properties(entry)

    def show_properties(self, entry):
        self.inspector.show()
        self.render_inspector([entry])
        path = entry["path"]

        def read():
            result = formats.inspect(self.manager.root, path)
            if not self.manager.root.read_only:
                self.manager.opened(path)
            return result

        def publish(result, error):
            if getattr(self, "inspected", None) == path:
                suffix = str(error) if error else f"Формат {result['category']} · {result['signature']}\nОбработчик {result['handler']}"
                self.inspect_text.set_text(self.inspect_text.get_text() + "\n\n" + suffix)

        self.application.submit(read, publish)

    def toggle_inspector(self):
        self.inspector.set_visible(not self.inspector.get_visible())
        if self.inspector.get_visible():
            self.render_inspector(self.tab().selected())

    def render_inspector(self, selection):
        for child in self.inspect_tools.get_children():
            child.destroy()
        self.inspected = None
        if len(selection) != 1 or selection[0]["kind"] not in {"file", "folder"}:
            self.inspect_title.set_text("Свойства")
            self.inspect_text.set_text("Выберите один объект")
            return
        entry = selection[0]
        self.inspected = entry["path"]
        self.inspect_title.set_text(formats.safe_label(entry["name"]))
        labels = [formats.safe_label(entry["path"])]
        if "modified_ns" in entry:
            labels += [timestamp(entry["modified_ns"]), human_size(entry["size"])]
        try:
            meta = self.manager.metadata(entry["path"])
        except ERRORS as error:
            self.inspect_text.set_text(str(error))
            return
        if meta["tags"]:
            labels.append("Теги · " + ", ".join(meta["tags"]))
        if meta["color"]:
            labels.append("Цвет · " + COLORS[meta["color"]])
        self.inspect_text.set_text("\n".join(labels))
        for label, callback in (
                ("Предпросмотр текста", lambda: self.inspect_action(entry, False)),
                ("SHA-256", lambda: self.inspect_action(entry, True)),
                ("Метки…", lambda: self.edit_tags(entry, meta)),
                ("Убрать из избранного" if meta["favorite"] else "В избранное",
                 lambda: self.save_tags(entry, meta["tags"], meta["color"], not meta["favorite"]))):
            if entry["kind"] == "folder" and label in {"Предпросмотр текста", "SHA-256"}:
                continue
            control = button(label, callback)
            if self.manager.root.read_only and label not in {"Предпросмотр текста", "SHA-256"}:
                control.set_sensitive(False)
            self.inspect_tools.pack_start(control, False, False, 0)
        self.inspect_tools.show_all()

    def inspect_action(self, entry, checksum):
        def read():
            if checksum:
                return self.manager.checksum(entry["path"])
            return formats.preview_text(self.manager.root, entry["path"])

        def publish(result, error):
            if error:
                self.notify(str(error))
            else:
                self.text_dialog("SHA-256" if checksum else "Предпросмотр текста", result)
        self.application.submit(read, publish)

    def text_dialog(self, title, value):
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.add_button("Закрыть", Gtk.ResponseType.CLOSE)
        dialog.set_default_size(580, 280)
        scroll = Gtk.ScrolledWindow()
        view = Gtk.TextView(monospace=True, editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        view.get_buffer().set_text(value)
        scroll.add(view)
        dialog.get_content_area().pack_start(scroll, True, True, 12)
        dialog.show_all()
        dialog.run()
        dialog.destroy()

    def edit_tags(self, entry, meta):
        dialog = Gtk.Dialog(title="Метки", transient_for=self, modal=True)
        dialog.set_default_size(360, -1)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Сохранить", Gtk.ResponseType.OK)
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16)
        tags = Gtk.Entry(text=", ".join(meta["tags"]), placeholder_text="Теги через запятую")
        tags.get_accessible().set_name("Теги через запятую")
        color = Gtk.ComboBoxText()
        color.append("", "Без цвета")
        for value, label in COLORS.items():
            color.append(value, label)
        color.set_active_id(meta["color"])
        color.get_accessible().set_name("Цвет")
        fields.pack_start(tags, False, False, 0)
        fields.pack_start(color, False, False, 0)
        dialog.get_content_area().add(fields)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK:
            self.save_tags(entry, [tag.strip() for tag in tags.get_text().split(",") if tag.strip()],
                           color.get_active_id() or "", meta["favorite"])
        dialog.destroy()

    def save_tags(self, entry, tags, color, favorite):
        try:
            self.manager.set_metadata(entry["path"], tags, color, favorite)
            self.render_inspector([entry])
        except ERRORS as error:
            self.notify(str(error))

    def ask(self, title, initial=""):
        dialog = Gtk.Dialog(title=title, transient_for=self, modal=True)
        dialog.set_default_size(390, -1)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Подтвердить", Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)
        entry = Gtk.Entry(text=formats.safe_label(initial), activates_default=True, margin=12)
        dialog.get_content_area().add(entry)
        dialog.show_all()
        accepted = dialog.run() == Gtk.ResponseType.OK
        value = entry.get_text()
        dialog.destroy()
        return value if accepted else None

    def notify(self, message):
        self.status.set_text(formats.safe_label(message))

    def confirm(self, title, detail):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, text=title,
                                   message_type=Gtk.MessageType.QUESTION, buttons=Gtk.ButtonsType.OK_CANCEL,
                                   secondary_text=detail)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.OK

    def create(self, directory):
        tab = self.tab()
        if not tab.path.startswith("/") or self.manager.root.read_only or self.working:
            return
        name = self.ask("Новая папка" if directory else "Новый файл")
        if name is not None:
            if not self.valid_name(name):
                return
            target = join(tab.path, name)
            self.run_job(lambda _: self.manager.create(target, directory=directory))

    def valid_name(self, name):
        from .local import validate_new_name
        try:
            validate_new_name(name)
        except (ValueError, OSError) as error:
            self.notify(str(error))
            return False
        return True

    def clipboard(self, move):
        entries = self.tab().selected()
        if entries and all(e["kind"] in {"folder", "file"} for e in entries):
            self.application.clipboard = (move, [item["path"] for item in entries])
            for window in self.application.get_windows():
                window.update_selection()
            self.status.set_text("Готово к перемещению" if move else "Готово к копированию")

    def paste(self):
        tab = self.tab()
        clip = self.application.clipboard
        if not clip or not tab.path.startswith("/") or self.working or self.manager.root.read_only:
            return
        move, paths = clip
        target = tab.path

        def operation(cancel):
            for source in paths:
                destination = join(target, PurePosixPath(source).name)
                if move:
                    self.manager.move(source, destination, cancel=cancel)
                else:
                    try:
                        self.manager.copy(source, destination, conflict="keep-both", cancel=cancel)
                    except ValueError:
                        if source != destination:
                            raise
                        self.manager.copy(source, join(target, "Копия " + PurePosixPath(source).name),
                                          conflict="keep-both", cancel=cancel)
        self.run_job(operation, clear_clipboard=move)

    def rename(self):
        rows = self.tab().selected()
        if len(rows) != 1 or self.manager.root.read_only or self.working:
            return
        entry = rows[0]
        name = self.ask("Переименовать", entry["name"])
        if name is None or name == entry["name"] or not self.valid_name(name):
            return
        target = join(str(PurePosixPath(entry["path"]).parent), name)
        self.run_job(lambda cancel: self.manager.move(entry["path"], target, cancel=cancel))

    def trash(self):
        rows = self.tab().selected()
        if not rows or self.manager.root.read_only or self.working:
            return
        if self.settings["confirm_trash"] and not self.confirm("Переместить в корзину?", f"Объектов {len(rows)}"):
            return

        def operation(cancel):
            for entry in rows:
                self.manager.trash(entry["path"], cancel=cancel)
        self.run_job(operation)

    def run_job(self, operation, *, clear_clipboard=False):
        if self.working:
            return
        self.working = True
        self.cancel_job = threading.Event()
        cancel = self.cancel_job
        self.update_selection()
        self.status.set_text("Выполняется операция…")

        def finished(_, error):
            self.working = False
            if not error and clear_clipboard:
                self.application.clipboard = None
            self.refresh()
            if error:
                detail = "Имя уже занято" if isinstance(error, FileExistsError) else str(error)
                dialog = Gtk.MessageDialog(transient_for=self, modal=True, text="Операция прервана",
                                           secondary_text=formats.safe_label(detail), buttons=Gtk.ButtonsType.CLOSE)
                dialog.run()
                dialog.destroy()

        self.application.submit(lambda: operation(cancel), finished)

    def stop_job(self):
        if self.cancel_job:
            self.cancel_job.set()

    def save_workspace(self):
        paths = [self.notebook.get_nth_page(i).path for i in range(self.notebook.get_n_pages())]
        paths = [path for path in paths if path.startswith("/")]
        if not paths or self.manager.root.read_only:
            return
        name = self.ask("Имя рабочего пространства")
        if name is not None:
            try:
                self.manager.save_workspace(name, paths)
                self.build_sidebar()
            except ERRORS as error:
                self.notify(str(error))

    def open_workspace(self, paths):
        for path in paths:
            self.add_tab(path)

    def apply_theme(self):
        theme = self.settings["theme"]
        gtk_settings = Gtk.Settings.get_default()
        gtk_settings.set_property("gtk-application-prefer-dark-theme", theme in {"dark", "contrast"})
        context = self.get_style_context()
        if theme == "contrast":
            context.add_class("contrast")
        else:
            context.remove_class("contrast")

    def toggle_sidebar(self):
        value = not self.side_scroll.get_visible()
        self.side_scroll.set_visible(value)
        if not self.manager.root.read_only:
            self.manager.set_setting("sidebar", value)

    def settings_dialog(self):
        dialog = Gtk.Dialog(title="Настройки UniFA", transient_for=self, modal=True)
        dialog.add_button("Закрыть", Gtk.ResponseType.CANCEL)
        dialog.add_button("Сохранить", Gtk.ResponseType.OK)
        form = Gtk.Grid(column_spacing=28, row_spacing=10, margin=20)
        controls = {}
        for index, (key, title, choices) in enumerate((
                ("theme", "Тема", {"system": "Системная", "light": "Светлая", "dark": "Тёмная", "contrast": "Контрастная"}),
                ("view", "Вид папок", {"auto": "По папке", "list": "Таблица", "gallery": "Галерея"}),
                ("sort", "Сортировка", {"name": "По имени", "kind": "По типу", "size": "По размеру", "modified": "По дате"}),
                ("start", "Папка при запуске", None), ("icon_size", "Размер элементов галереи", None),
                ("hidden", "Показывать скрытые файлы", None), ("extensions", "Показывать расширения", None),
                ("confirm_trash", "Подтверждать отправку в корзину", None),
                ("verify_copy", "Проверять копию по SHA-256", None))):
            value = self.settings[key]
            if choices:
                control = Gtk.ComboBoxText()
                for option, label in choices.items():
                    control.append(option, label)
                control.set_active_id(value)
                read = control.get_active_id
            elif type(value) is bool:
                control = Gtk.CheckButton(active=value)
                read = control.get_active
            elif type(value) is int:
                control = Gtk.SpinButton.new_with_range(32, 96, 4)
                control.set_value(value)
                read = control.get_value_as_int
            else:
                control = Gtk.Entry(text=value)
                read = control.get_text
            control.set_sensitive(not self.manager.root.read_only)
            controls[key] = read
            label = Gtk.Label(label=title, xalign=0)
            label.get_accessible().set_name(title)
            control.get_accessible().set_name(title)
            form.attach(label, 0, index, 1, 1)
            form.attach(control, 1, index, 1, 1)
        dialog.get_content_area().add(form)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK and not self.manager.root.read_only:
            try:
                for key, read in controls.items():
                    self.manager.set_setting(key, read())
            except ERRORS as error:
                self.notify(str(error))
            self.settings = self.manager.settings()
            self.apply_theme()
            self.refresh()
        dialog.destroy()

    def keyboard(self, _widget, event):
        key = Gdk.keyval_name(event.keyval)
        if isinstance(self.get_focus(), Gtk.Entry) and key not in {"Escape", "F5"}:
            if not (event.state & Gdk.ModifierType.CONTROL_MASK and key in {"l", "t", "w", "n"}):
                return False
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            action = {"l": self.address.grab_focus, "f": self.search.grab_focus, "t": self.new_tab,
                      "w": lambda: self.remove_tab(self.tab()),
                      "n": lambda: self.application.window(self.tab().path) if not shift else self.create(True),
                      "c": lambda: self.clipboard(False), "x": lambda: self.clipboard(True),
                      "v": self.paste}.get(key.lower())
        elif event.state & Gdk.ModifierType.MOD1_MASK:
            action = {"Left": lambda: self.history(-1), "Right": lambda: self.history(1), "Up": self.up}.get(key)
        else:
            action = {"F2": self.rename, "F5": self.refresh, "Delete": self.trash}.get(key)
        if action:
            action()
            return True
        return False

    def closing(self, *_):
        if self.working:
            self.stop_job()
            return True
        for i in range(self.notebook.get_n_pages()):
            self.notebook.get_nth_page(i).cancel.set()
        if not self.manager.root.read_only:
            width, height = self.get_size()
            for key, value in (("width", width), ("height", height)):
                try:
                    self.manager.set_setting(key, value)
                except (OSError, ValueError):
                    pass
        return False


class Application(Gtk.Application):
    def __init__(self, manager, files=()):
        super().__init__(application_id="io.github.Ketsuneban.UniFA",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.manager = manager
        self.files = files
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="unifa")
        self.thumbnails = ThreadPoolExecutor(max_workers=2, thread_name_prefix="unifa-thumbnail")
        self.clipboard = None
        self.connect("activate", self.activate_app)

    def submit(self, operation, callback, *, pool=None):
        future = (pool or self.pool).submit(operation)

        def completed(result):
            try:
                value = result.result()
            except ERRORS as error:
                GLib.idle_add(callback, None, error)
            else:
                GLib.idle_add(callback, value, None)

        future.add_done_callback(completed)
        return future

    def window(self, path):
        window = Window(self, path)
        window.present()
        return window

    def activate_app(self, *_):
        css = Gtk.CssProvider()
        css.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        start = self.manager.settings()["start"]
        window = self.window("home" if start == "/" else start)
        for file in self.files:
            try:
                path = self.manager.root.logical(file)
                entry = self.manager.root.stat(path)
                if entry["kind"] == "folder":
                    window.go(path)
                else:
                    window.go(str(PurePosixPath(path).parent))
                    window.show_properties(entry)
            except ERRORS as error:
                window.notify(str(error))


def main(manager, files):
    application = Application(manager, files)
    try:
        return application.run([])
    finally:
        application.pool.shutdown(wait=True, cancel_futures=True)
        application.thumbnails.shutdown(wait=True, cancel_futures=True)
