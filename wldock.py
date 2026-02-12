#!/usr/bin/env python3
import json

import os
import sys
import argparse


import subprocess
import shlex
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk4LayerShell", "1.0")
import unicodedata
import re
from gi.repository import Gtk, Gdk, GLib, Gtk4LayerShell, Pango




# ---------------- CSS ---------------- #
CSS = """
window { background: transparent; }

.running-dot {
    background-color: white;
    border-radius: 999px;
    min-width: 6px;
    min-height: 6px;
    opacity: 0.9;
}

/* Dock */
.dock-background {
    padding: 12px;
    background-color: rgba(45,45,50,0.85);
    box-shadow: rgba(255,255,255,0.17) 0 0 0 1px inset;
    border-radius: 19px;
    opacity: 0;
    transform: translateY(6px);
    transition: opacity 400ms cubic-bezier(0.16, 1, 0.3, 1), 
                transform 400ms cubic-bezier(0.16, 1, 0.3, 1);
}
.dock-background.dock-visible {
    opacity: 1;
    transform: translateY(0);
}

.dock-icon {
    padding: 5px;
    border-radius: 15px;
    background:transparent;
    color: white;
}
.dock-icon:hover {
    background-color: rgba(255,255,255,0.10);
}
/* Custom Tooltip Popover */
popover.dock-popover contents {
    background-color: rgba(22, 22, 26, 0.95);
    color: white;
    border-radius: 12px;
    padding: 6px 12px;
    border: 1px solid rgba(255,255,255,0.1);
    box-shadow: 0 4px 12px rgba(0,0,0,0.3);
    margin-bottom: 12px;
}
.dock-popover-label {
    font-size: 13px;
    font-weight: 600;
}
scrollbar {
    min-height: 0;
    min-width: 0;
    opacity: 0;
}
scrollbar trough, scrollbar slider {
    min-height: 0;
    min-width: 0;
    opacity: 0;
}

@keyframes pulse {
    0% { transform: scale(1); }
    50% { transform: scale(1.15); }
    100% { transform: scale(1); }
}
.pulse-click {
    animation: pulse 300ms cubic-bezier(0.16, 1, 0.3, 1);
}
.dock-separator {
    background-color: rgba(255, 255, 255, 0.2);
    min-width: 1px;
    margin: 10px 8px;
    min-height: 58px;
    align-self: center;
}
"""

# ---------------- TITLE NORMALIZATION ---------------- #
_DASH_TRANSLATION = str.maketrans({
    "\u2010": "-",  # hyphen
    "\u2011": "-",  # non-breaking hyphen
    "\u2012": "-",  # figure dash
    "\u2013": "-",  # en dash
    "\u2014": "-",  # em dash
    "\u2212": "-",  # minus sign
    "\u2043": "-",  # hyphen bullet
})
_ZERO_WIDTH_RE = re.compile(r"[\u200B-\u200D\uFEFF]")

def normalize_title(s: str) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = _ZERO_WIDTH_RE.sub("", s)
    s = s.translate(_DASH_TRANSLATION)
    return " ".join(s.split())

# ---------------- HELPERS ---------------- #
def load_user_css():
    path = os.path.expanduser("~/.config/wloverview/style.css")
    if not os.path.exists(path):
        return

    provider = Gtk.CssProvider()
    try:
        provider.load_from_path(path)
    except (GLib.Error, RuntimeError) as e:

        print(f"[wloverview] Failed to load user CSS: {e}")
        return

    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(),
        provider,
        Gtk.STYLE_PROVIDER_PRIORITY_USER,
    )

load_user_css()



def expand_tilde_variants(title: str):
    if "~" not in title:
        return [title]

    home = os.path.expanduser("~")
    return [
        title,
        title.replace("~", home, 1),
    ]


def get_windows():
    """
    wlrctl toplevel list output lines are expected as:
      appid:title
    """
    try:
        raw = subprocess.check_output(["wlrctl", "toplevel", "list"], text=True)
    except (subprocess.CalledProcessError, FileNotFoundError, OSError):

        return []

    out = []
    for line in raw.splitlines():
        if ":" not in line:
            continue

        appid, title = line.split(":", 1)
        appid = appid.strip()
        title = title.strip()

        # Exclude this overview window
        if appid == "org.broomlabs.wloverview" :
            continue

        out.append((appid, title, normalize_title(title)))

    return out

def load_dock_config():
    path = os.path.expanduser("~/.config/wloverview/config.json")
    default_config = {"autohide": True, "items": []}
    
    if not os.path.exists(path):
        return default_config
        
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
            
            # Case 1: Legacy format (list of items)
            if isinstance(data, list):
                return {"autohide": True, "items": data}
            
            # Case 2: New format (dict with global settings)
            if isinstance(data, dict):
                return {
                    "autohide": data.get("autohide", True),
                    "items": data.get("items", [])
                }
                
            return default_config
    except (json.JSONDecodeError, OSError, FileNotFoundError):
        return default_config

def save_dock_config(config):
    path = os.path.expanduser("~/.config/wloverview/config.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=4)
    except OSError:
        pass


def expand_tokens(argv):
    return [os.path.expanduser(os.path.expandvars(t)) for t in argv]

_ICON_CACHE = {}

def pick_icon_name(icon_theme: Gtk.IconTheme, appid: str) -> str:
    """
    Resolve an icon name for a tile from an app_id.
    Tries:
      1) Cache lookup
      2) exact appid
      3) dashified appid (common theme naming)
      4) fallback
    """
    if not appid:
        return "applications-system"
    
    if appid in _ICON_CACHE:
        return _ICON_CACHE[appid]

    res = "applications-system"
    if icon_theme.has_icon(appid):
        res = appid
    else:
        dashified = appid.replace(".", "-").replace("_", "-")
        if dashified and icon_theme.has_icon(dashified):
            res = dashified
    
    _ICON_CACHE[appid] = res
    return res

# ---------------- MAIN WINDOW LOGIC ---------------- #
class MainWindowHelper:
    def __init__(self, window, config):
        self.window = window
        self.config = config
        self.autohide = config.get("autohide", True)
        self.windows = []
        self.is_revealed = False
        self.active_popover = None
        self.tooltip_popovers = []
        self.prev_windows_hash = ""
        self.leave_timeout_id = 0
        self.menu_timeout_id = 0 # Tracking for menu hover-off delay
        self.poll_id = 0
        
        # Stateful widgets
        self.dock = None
        self.pinned_widgets = {}  # app_id -> widget (Overlay)
        self.dynamic_widgets = {} # app_id -> widget (Revealer)
        
        # Sizing scales
        self.base_icon_size = 64
        self.base_item_size = 74
        self.current_icon_size = 64
        self.current_item_size = 74
        self.current_dot_margin = 71
        
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        
        # Create dock immediately
        self._init_dock()

    def _init_dock(self):
        self.dock = Gtk.Box(spacing=0)
        self.dock.add_css_class("dock-background")
        
        self.pinned_box = Gtk.Box(spacing=4)
        self.dynamic_box = Gtk.Box(spacing=4)
        
        # Separator with revealer for smooth entry/exit
        self.sep_revealer = Gtk.Revealer()
        self.sep_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.sep_revealer.set_transition_duration(250)
        
        separator = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        separator.add_css_class("dock-separator")
        separator.set_valign(Gtk.Align.CENTER)
        self.sep_revealer.set_child(separator)
        
        self.dock.append(self.pinned_box)
        self.dock.append(self.sep_revealer)
        self.dock.append(self.dynamic_box)

        # Interaction logic - only add autohide controllers if enabled
        if self.autohide:
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", self._on_dock_enter)
            motion.connect("leave", self._on_dock_leave)
            self.dock.add_controller(motion)
            
        # Wrap dock in ScrolledWindow
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.scroller.set_child(self.dock)
        self.scroller.set_propagate_natural_width(True)
        # Using a very large max width so it only scrolls if exceeding screen
        
        self.window.set_child(self.scroller)

        # Settings click handler (background)
        # Note: attach to scroller or dock? Dock is better for context menu
        click_gesture = Gtk.GestureClick()
        click_gesture.set_button(3) # Right click
        click_gesture.connect("pressed", self._on_dock_background_clicked)
        # We need to add controller to the dock background, which is the box
        self.dock.add_controller(click_gesture)

    def start_polling(self):
        self.update_running_state()
        self._set_polling_interval()

    def _set_polling_interval(self):
        if self.poll_id:
            GLib.source_remove(self.poll_id)
        
        # Poll faster (50ms) when visible for snappiness
        # Poll slower (2s) when hidden to save CPU
        interval = 50 if (self.is_revealed or not self.autohide) else 2000
        self.poll_id = GLib.timeout_add(interval, self.update_running_state)

    def _calculate_dynamic_size(self):
        # 1. Get monitor width
        display = Gdk.Display.get_default()
        monitors = display.get_monitors()
        if monitors.get_n_items() == 0:
            return # Fallback to defaults
            
        monitor = monitors.get_item(0) # Primary or first monitor
        geometry = monitor.get_geometry()
        screen_width = geometry.width
        
        # 2. Estimate total width needed at base size
        items = self.config.get("items", [])
        num_pinned = len([e for e in items if e.get("app_id") or e.get("icon")])
        num_dynamic = len(self.dynamic_widgets)
        has_sep = (num_pinned > 0 and num_dynamic > 0)
        
        total_items = num_pinned + num_dynamic + (0.5 if has_sep else 0)
        
        # Dock padding is 12px on each side (24 total)
        # Item spacing is 4px
        padding_and_spacing = 24 + (total_items * 4)
        available_width = screen_width - padding_and_spacing - 64 # extra margin
        
        required_width = total_items * self.base_item_size
        
        if required_width > available_width:
            self.current_item_size = max(32, available_width / total_items)
            # Maintain 64/74 ratio roughly
            self.current_icon_size = int(self.current_item_size * (64/74))
            # Adjust dot margin (base 71 for 74 item)
            self.current_dot_margin = int(self.current_item_size * (71/74))
        else:
            self.current_item_size = self.base_item_size
            self.current_icon_size = self.base_icon_size
            self.current_dot_margin = 71

    def update_running_state(self):
        self.windows = get_windows()
        
        current_hash = str(self.windows)
        has_changed = (current_hash != self.prev_windows_hash)
        self.prev_windows_hash = current_hash

        if self.active_popover:
            return True

        if has_changed:
            self._calculate_dynamic_size() # Recalculate if items changed
            self.update_dock_items()
            
            # Force resize/layout update for the scroller & window whenever items change
            # This fixes the issue where added icons are cut off until an external event
            # Trigger once early, and once after animation (300ms)
            GLib.timeout_add(50, self._force_compositor_resize)
            GLib.timeout_add(300, self._force_compositor_resize)
            
        # Re-queue with potentially new adaptive interval
        self._set_polling_interval()
        return False # Stop the old timer, we've queued a new one

    def update_dock_items(self):
        running_apps = {appid for appid, *_ in self.windows}
        icon_theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        
        # Ensure dock visibility class
        if (self.is_revealed or not self.autohide):
            self.dock.add_css_class("dock-visible")
        else:
            self.dock.remove_css_class("dock-visible")

        # 1. Update Pinned Items
        items = self.config.get("items", [])
        pinned_app_ids = set()
        
        for e in items:
            app_id = e.get("app_id") or e.get("icon")
            pinned_app_ids.add(app_id)
            
            # Create if missing
            if app_id not in self.pinned_widgets:
                w, dot = self._create_dock_item_widget(e)
                self.pinned_widgets[app_id] = (w, dot)
                self.pinned_box.append(w)
            
            # Update state and size
            w, dot = self.pinned_widgets[app_id]
            btn = w.get_child()
            btn.set_size_request(int(self.current_item_size), int(self.current_item_size))
            icon = btn.get_child()
            if isinstance(icon, Gtk.Image):
                icon.set_pixel_size(int(self.current_icon_size))
            if dot:
                dot.set_margin_top(int(self.current_dot_margin))
                is_running = bool(app_id) and (app_id in running_apps)
                dot.set_visible(is_running)

        # 2. Update Dynamic Items
        # Identify current dynamic apps
        current_dynamic_appids = set(self.dynamic_widgets.keys())
        
        # Identify target dynamic apps (running but not pinned)
        target_dynamic_appids = set()
        
        # We want to preserve order from windows list if possible, but mainly just ensure existence
        for appid, raw_title, _ in self.windows:
            if appid not in pinned_app_ids:
                target_dynamic_appids.add(appid)
                
                if appid not in self.dynamic_widgets:
                    # New dynamic item
                    entry = {
                        "app_id": appid,
                        "icon": pick_icon_name(icon_theme, appid),
                        "title": raw_title,
                        "exec": None,
                        "is_dynamic": True
                    }
                    w, dot = self._create_dock_item_widget(entry)
                    
                    # Wrap in revealer for animation
                    revealer = Gtk.Revealer()
                    revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_RIGHT)
                    revealer.set_transition_duration(250)
                    revealer.set_child(w)
                    
                    self.dynamic_box.append(revealer)
                    revealer.set_reveal_child(True)
                    
                    self.dynamic_widgets[appid] = (revealer, dot)

        # Update sizes for existing dynamic items
        for appid, (revealer, dot) in self.dynamic_widgets.items():
            w = revealer.get_child()
            if w:
                btn = w.get_child()
                btn.set_size_request(int(self.current_item_size), int(self.current_item_size))
                icon = btn.get_child()
                if isinstance(icon, Gtk.Image):
                    icon.set_pixel_size(int(self.current_icon_size))
            if dot:
                dot.set_margin_top(int(self.current_dot_margin))

        # 3. Remove old dynamic items

        to_remove = current_dynamic_appids - target_dynamic_appids
        for appid in to_remove:
            revealer, _ = self.dynamic_widgets.pop(appid)
            child = revealer.get_child()
            if child:
                child.set_opacity(0.0) # Instant vanish
            
            # Keep the gap for a small moment before resizing
            # e.g., 50ms delay + 150ms close animation
            def _start_close(r=revealer):
                r.set_transition_duration(150) 
                r.set_reveal_child(False)
                return False

            GLib.timeout_add(50, _start_close)
            
            # Cleanup after animation (50ms + 150ms + 50ms buffer)
            def _cleanup(r=revealer, d=self.dynamic_box, w=self.window):
                if not r.get_reveal_child():
                   d.remove(r)
                   # Force immediate reallocation of the dock box
                   d.queue_allocate()
                   w.queue_resize()
                   
                   self._force_compositor_resize()
                   
                   if w.get_visible():
                       w.present()

                return False
                
            GLib.timeout_add(300, _cleanup)

        # Update dots for dynamic items (should always be visible if they exist, but good to be explicit)
        for appid, (revealer, dot) in self.dynamic_widgets.items():
             if dot:
                 dot.set_visible(True)

        # 4. Update Separator Visibility
        has_pinned = any(e.get("app_id") or e.get("icon") for e in items)
        has_dynamic = len(self.dynamic_widgets) > 0
        self.sep_revealer.set_reveal_child(has_pinned and has_dynamic)

    def populate(self):
        # Legacy entry point, mapped to update
        self.update_dock_items()

    def reveal(self):
        if self.is_revealed:
            return
        self.is_revealed = True
        self.update_dock_items()
        self.window.set_visible(True)
        # Faster polling while revealed
        self._set_polling_interval()
        
        # Small delay to ensure CSS transition works
        GLib.timeout_add(10, lambda: self.dock.add_css_class("dock-visible") if self.dock else None)
        self._on_dock_enter()

    def conceal(self):
        if not self.autohide:
            return
        if self.active_popover:
            return
        if not self.is_revealed:
            return
        self.is_revealed = False
        if self.dock:
            self.dock.remove_css_class("dock-visible")
        
        # Slower polling while hidden
        self._set_polling_interval()
        
        # Delay actual hiding until animation finishes (400ms + buffer)
        GLib.timeout_add(450, self._actually_hide)

    def _actually_hide(self):
        if not self.is_revealed:
            self.window.set_visible(False)
        return False

    def _on_dock_background_clicked(self, gesture, n_press, x, y):
        # Force close any existing popover first
        if self.active_popover:
            try:
                self.active_popover.unparent()
            except:
                pass
            self.active_popover = None
            
        # Create a transient popover for the context menu
        popover = Gtk.Popover()
        popover.set_parent(self.dock)
        self.active_popover = popover
        
        # Position at click coordinates
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        
        # Style it similar to other popovers
        popover.add_css_class("dock-popover")
        popover.set_has_arrow(False)
        popover.set_autohide(True)
        
        # Cleanup when closed
        def on_closed(p):
            if self.active_popover == p:
                self.active_popover = None
            try:
                p.unparent()
            except:
                pass
            self._on_dock_leave()
        popover.connect("closed", on_closed)
        
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        vbox.set_margin_top(4)
        vbox.set_margin_bottom(4)
        vbox.set_margin_start(4)
        vbox.set_margin_end(4)
        popover.set_child(vbox)
        
        # Interaction tracker
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_menu_interaction_enter)
        motion.connect("leave", self._on_menu_interaction_leave)
        motion.connect("enter", self._on_dock_enter)
        motion.connect("leave", self._on_dock_leave)
        vbox.add_controller(motion)
        
        settings_btn = Gtk.Button()
        settings_label = Gtk.Label(label="Settings")
        settings_label.set_xalign(0) # Left align
        settings_btn.set_child(settings_label)
        settings_btn.set_has_frame(False)
        settings_btn.add_css_class("dock-popover-label")
        settings_btn.set_halign(Gtk.Align.FILL)
        settings_btn.set_hexpand(True)
        
        def on_settings_clicked(_):
            self.launch("/home/david/bin/dock-edit.py")
            popover.popdown()
            
        settings_btn.connect("clicked", on_settings_clicked)
        vbox.append(settings_btn)
        popover.popup()
        
    def _on_dock_enter(self, *_):
        if self.leave_timeout_id:
            GLib.source_remove(self.leave_timeout_id)
            self.leave_timeout_id = 0

    def _on_dock_leave(self, *_):
        if self.leave_timeout_id:
            GLib.source_remove(self.leave_timeout_id)
        
        # INHIBIT: Don't auto-hide if a window menu is currently open
        if self.active_popover:
            # Also check if we should start the menu's own hide timer
            self._on_menu_interaction_leave()
            return
            
        self.leave_timeout_id = GLib.timeout_add(1500, self.conceal)

    def _on_menu_interaction_enter(self, *_):
        if self.menu_timeout_id:
            GLib.source_remove(self.menu_timeout_id)
            self.menu_timeout_id = 0

    def _on_menu_interaction_leave(self, *_):
        if self.menu_timeout_id:
            GLib.source_remove(self.menu_timeout_id)
        self.menu_timeout_id = GLib.timeout_add(100, self._dismiss_active_menu)

    def _dismiss_active_menu(self):
        self.menu_timeout_id = 0
        if self.active_popover:
            self.active_popover.popdown()
        return False

    def _create_dock_item_widget(self, e):
        """
        Creates and returns (overlay_widget, dot_widget)
        """
        icon_name = e.get("icon")
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(int(self.current_icon_size))

        btn = Gtk.Button(child=icon)
        btn.add_css_class("dock-icon")
        btn.set_focusable(False)

        # Custom Tooltip via Popover
        tt_text = e.get("title") or e.get("app_id") or e.get("icon")
        tt_label = Gtk.Label(label=tt_text)
        tt_label.add_css_class("dock-popover-label")

        popover = Gtk.Popover()
        popover.set_child(tt_label)
        popover.set_parent(btn)
        popover.set_has_arrow(False)
        popover.set_position(Gtk.PositionType.TOP)
        popover.add_css_class("dock-popover")
        popover.set_autohide(False)
        self.tooltip_popovers.append(popover)

        hover_ctrl = Gtk.EventControllerMotion()
        def on_tooltip_enter(*_):
            # INHIBIT: Don't show tooltips if a window group menu is open
            if self.active_popover:
                return
            popover.popup()
        hover_ctrl.connect("enter", on_tooltip_enter)
        hover_ctrl.connect("leave", lambda *_, p=popover: p.popdown())
        btn.add_controller(hover_ctrl)

        btn.set_size_request(int(self.current_item_size), int(self.current_item_size))

        overlay_btn = Gtk.Overlay()
        overlay_btn.set_child(btn)

        app_id = e.get("app_id") or e.get("icon")
        cmd = e.get("exec")
        
        dot = Gtk.Box()
        dot.add_css_class("running-dot")
        dot.set_halign(Gtk.Align.CENTER)
        dot.set_valign(Gtk.Align.START)
        dot.set_margin_top(int(self.current_dot_margin))
        dot.set_visible(False) # Start filtered
        overlay_btn.add_overlay(dot)

        # ---- Click handling ----
        gesture = Gtk.GestureClick()
        gesture.set_button(0) # All buttons
        
        def on_click(g, _n_press, _x, _y, cmd=cmd, app_id=app_id):
            button = g.get_current_button()
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            
            # Trigger pulse animation for all click types
            btn.add_css_class("pulse-click")
            GLib.timeout_add(350, lambda: btn.remove_css_class("pulse-click"))
            
            is_running = any(w[0] == app_id for w in self.windows)

            if button == 2 and cmd: # Middle click
                self.launch(cmd)
                return

            if button == 3: # Right click
                self._show_window_menu(btn, app_id, cmd=cmd)
                return

            if button == 1: # Left click
                if is_running:
                    self.focus_appid_best(app_id)
                elif cmd:
                    self.launch(cmd)
                self.conceal()

        gesture.connect("pressed", on_click)
        btn.add_controller(gesture)

        # Menu interaction tracking
        item_hover = Gtk.EventControllerMotion()
        item_hover.connect("enter", self._on_menu_interaction_enter)
        item_hover.connect("leave", self._on_menu_interaction_leave)
        btn.add_controller(item_hover)
        
        return overlay_btn, dot


        dock.append(overlay_btn)

    def _show_window_menu(self, btn, app_id, cmd=None):
        # Force close any existing popover first
        if self.active_popover:
            try:
                self.active_popover.unparent()
            except:
                pass
            self.active_popover = None
            
        curr_wins = [(a, tr, tn) for (a, tr, tn) in self.windows if a == app_id]
        
        popover = Gtk.Popover()
        popover.set_has_arrow(False)
        popover.set_autohide(True)
        popover.set_parent(btn)
        popover.add_css_class("dock-popover")
        self.active_popover = popover
        
        # Cleanup when closed
        def on_closed(p):
            if self.active_popover == p:
                self.active_popover = None
            try:
                p.unparent()
            except:
                pass
            self._on_dock_leave() # Trigger auto-hide check
        popover.connect("closed", on_closed)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vbox.set_margin_start(4)
        vbox.set_margin_end(4)
        vbox.set_margin_top(4)
        vbox.set_margin_bottom(4)
        popover.set_child(vbox)
        
        # Interaction tracker
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_menu_interaction_enter)
        motion.connect("leave", self._on_menu_interaction_leave)
        # Also treat menu interaction as dock interaction to prevent hiding
        motion.connect("enter", self._on_dock_enter)
        motion.connect("leave", self._on_dock_leave)
        vbox.add_controller(motion)

        # 1. Window List / Close Options
        if len(curr_wins) > 1:
            # Close All Header
            close_all_btn = Gtk.Button()
            ca_lbl = Gtk.Label(label="Close All")
            ca_lbl.set_xalign(0)
            close_all_btn.set_child(ca_lbl)
            close_all_btn.set_has_frame(False)
            close_all_btn.add_css_class("dock-popover-label")
            close_all_btn.set_halign(Gtk.Align.FILL)
            close_all_btn.set_hexpand(True)
            
            def on_close_all(*_):
                for aid, raw, _ in curr_wins:
                    subprocess.Popen(["wlrctl", "toplevel", "close", f"app_id:{aid}", f"title:{raw}"])
                popover.popdown()
                
            close_all_btn.connect("clicked", on_close_all)
            vbox.append(close_all_btn)
            vbox.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            for aid, raw_title, norm_title in curr_wins:
                row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                
                win_btn = Gtk.Button()
                lbl = Gtk.Label(label=raw_title)
                lbl.set_xalign(0)
                lbl.set_ellipsize(Pango.EllipsizeMode.END)
                win_btn.set_child(lbl)
                win_btn.set_has_frame(False)
                win_btn.add_css_class("dock-popover-label")
                win_btn.set_halign(Gtk.Align.FILL)
                win_btn.set_hexpand(True)
                win_btn.connect("clicked", lambda _, a=aid, tr=raw_title, tn=norm_title: (self.focus_window(a, tr, tn), popover.popdown()))
                
                close_icon = Gtk.Image.new_from_icon_name("window-close-symbolic")
                close_icon.set_pixel_size(12)
                cbtn = Gtk.Button(child=close_icon)
                cbtn.set_has_frame(False)
                cbtn.add_css_class("dock-popover-close")
                cbtn.set_valign(Gtk.Align.CENTER)
                cbtn.connect("clicked", lambda _, a=aid, t=raw_title: (subprocess.Popen(["wlrctl", "toplevel", "close", f"app_id:{a}", f"title:{t}"]), popover.popdown()))
                
                row_box.append(win_btn)
                row_box.append(cbtn)
                vbox.append(row_box)

        elif len(curr_wins) == 1:
            aid, raw, _ = curr_wins[0]
            close_btn = Gtk.Button()
            lbl = Gtk.Label(label="Close")
            lbl.set_xalign(0)
            close_btn.set_child(lbl)
            close_btn.set_has_frame(False)
            close_btn.add_css_class("dock-popover-label")
            close_btn.set_halign(Gtk.Align.FILL)
            close_btn.set_hexpand(True)
            close_btn.connect("clicked", lambda _: (subprocess.Popen(["wlrctl", "toplevel", "close", f"app_id:{aid}", f"title:{raw}"]), popover.popdown()))
            vbox.append(close_btn)

        # 2. Pin/Unpin/Launch
        if len(curr_wins) > 0:
            vbox.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            
        if cmd:
            launch_btn = Gtk.Button()
            l_lbl = Gtk.Label(label="Launch New" if len(curr_wins) > 0 else "Launch")
            l_lbl.set_xalign(0)
            launch_btn.set_child(l_lbl)
            launch_btn.set_has_frame(False)
            launch_btn.add_css_class("dock-popover-label")
            launch_btn.set_halign(Gtk.Align.FILL)
            launch_btn.set_hexpand(True)
            launch_btn.connect("clicked", lambda _: (self.launch(cmd), popover.popdown()))
            vbox.append(launch_btn)

        is_pinned = any(item.get("app_id") == app_id or item.get("icon") == app_id for item in self.config.get("items", []))
        pin_btn = Gtk.Button()
        p_lbl = Gtk.Label(label="Unpin from Dock" if is_pinned else "Pin to Dock")
        p_lbl.set_xalign(0)
        pin_btn.set_child(p_lbl)
        pin_btn.set_has_frame(False)
        pin_btn.add_css_class("dock-popover-label")
        pin_btn.set_halign(Gtk.Align.FILL)
        pin_btn.set_hexpand(True)
        
        def on_pin_clicked(_):
            items = self.config.get("items", [])
            if is_pinned:
                self.config["items"] = [i for i in items if i.get("app_id") != app_id and i.get("icon") != app_id]
            else:
                new_item = {"icon": app_id}
                if cmd: new_item["exec"] = cmd
                if app_id: new_item["app_id"] = app_id
                self.config["items"].append(new_item)
            save_dock_config(self.config)
            popover.popdown()
            self.update_dock_items()

        pin_btn.connect("clicked", on_pin_clicked)
        vbox.append(pin_btn)

        # Ensure we kill pending leave animations
        self._on_dock_enter()
        self._on_menu_interaction_enter()
        popover.popup()

    def launch(self, cmd):
        if not cmd:
            self.conceal()
            return
        argv = expand_tokens(shlex.split(cmd))
        env = os.environ.copy()
        if "LD_PRELOAD" in env:
            del env["LD_PRELOAD"]
        subprocess.Popen(argv, env=env)
        self.conceal()

    # ---------- wlrctl helpers ----------
    def _wlrctl_focus_try(self, appid: str, title: str | None):
        key_variants = ["app_id", "app-id"]
        tries = []
        if appid and title:
            for k in key_variants:
                for t in expand_tilde_variants(title):
                    tries.append(["wlrctl", "toplevel", "focus", f"{k}:{appid}", f"title:{t}"])
        if title:
            tries.append(["wlrctl", "toplevel", "focus", f"title:{title}"])
        if appid:
            for k in key_variants:
                tries.append(["wlrctl", "toplevel", "focus", f"{k}:{appid}"])
        for cmd in tries:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if "title:" in " ".join(cmd):
                return
                
    def focus_window(self, appid, title_raw, title_norm):
        self._wlrctl_focus_try(appid, title_raw)
        if title_norm and title_norm != title_raw:
            self._wlrctl_focus_try(appid, title_norm)

    def focus_appid_best(self, appid: str):
        candidates = [(a, tr, tn) for (a, tr, tn) in self.windows if a == appid]
        if candidates:
            a, tr, tn = candidates[0]
            self.focus_window(a, tr, tn)
        else:
            self._wlrctl_focus_try(appid, None)

    def _force_compositor_resize(self):
        """
        Toggles the bottom margin to force the compositor to re-evaluate the window surface size.
        This fixes issues where the dock grows/shrinks but the surface remains the old size.
        """
        w = self.window
        # STABILITY: Toggle margin in two steps to ensure compositor sees the change
        # Set to 13, wait 10ms, then set back to 12.
        Gtk4LayerShell.set_margin(w, Gtk4LayerShell.Edge.BOTTOM, 13)
        GLib.timeout_add(10, lambda: Gtk4LayerShell.set_margin(w, Gtk4LayerShell.Edge.BOTTOM, 12))
        return False

def main():
    try:
        Gdk.set_allowed_backends("wayland")
    except Exception:
        pass

    # Parse arguments
    parser = argparse.ArgumentParser()
    parser.add_argument("--always-visible", action="store_true", help="Disable autohide")
    # Use parse_known_args so we don't choke on Gtk/Gdk arguments
    args, unknown = parser.parse_known_args()

    app = Gtk.Application(application_id="org.wldock")

    def on_activate(app):
        config = load_dock_config()
        autohide = config.get("autohide", True)
        
        if args.always_visible:
            autohide = False
            config["autohide"] = False

        # 1. Main Window
        win = Gtk.Window()
        win.set_application(app)
        win.set_name("wldock")
        win.set_decorated(False)
        
        Gtk4LayerShell.init_for_window(win)
        Gtk4LayerShell.set_namespace(win, "wldock")
        Gtk4LayerShell.set_layer(win, Gtk4LayerShell.Layer.OVERLAY)
        Gtk4LayerShell.set_anchor(win, Gtk4LayerShell.Edge.BOTTOM, True)
        Gtk4LayerShell.set_margin(win, Gtk4LayerShell.Edge.BOTTOM, 12)
        
        # Enbale keyboard interactivity on demand for popups (menus)
        Gtk4LayerShell.set_keyboard_mode(win, Gtk4LayerShell.KeyboardMode.ON_DEMAND)
        
        helper = MainWindowHelper(win, config)
        helper.start_polling()
        
        if autohide:
            # 2. Trigger Window (8px strip at the bottom)
            trigger = Gtk.Window()
            trigger.set_application(app)
            Gtk4LayerShell.init_for_window(trigger)
            Gtk4LayerShell.set_namespace(trigger, "wldock-trigger")
            Gtk4LayerShell.set_layer(trigger, Gtk4LayerShell.Layer.OVERLAY)
            Gtk4LayerShell.set_anchor(trigger, Gtk4LayerShell.Edge.BOTTOM, True)
            Gtk4LayerShell.set_anchor(trigger, Gtk4LayerShell.Edge.LEFT, True)
            Gtk4LayerShell.set_anchor(trigger, Gtk4LayerShell.Edge.RIGHT, True)
            Gtk4LayerShell.set_keyboard_mode(trigger, Gtk4LayerShell.KeyboardMode.NONE)
            trigger.set_focusable(False)
            trigger.set_can_target(True)
            
            # 8px height makes it much easier to hit correctly
            trigger.set_default_size(-1, 8)
            
            # Transparent but NOT empty (1% opacity ensures it catches mouse events)
            trigger_box = Gtk.Box()
            trigger_box.set_size_request(-1, 8)
            trigger.set_child(trigger_box)
            
            trigger_provider = Gtk.CssProvider()
            trigger_provider.load_from_string("window { background: rgba(0, 0, 0, 0.01); }")
            trigger.get_style_context().add_provider(trigger_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            
            trigger_motion = Gtk.EventControllerMotion()
            def on_trigger_enter(*_):
                with open("/tmp/wldock.log", "a", encoding="utf-8") as f:
                    f.write("Trigger entered\n")
                helper.reveal()
            trigger_motion.connect("enter", on_trigger_enter)
            trigger.add_controller(trigger_motion)
            
            # Show trigger, main window starts hidden
            trigger.present()
            win.set_visible(False)
            with open("/tmp/wldock.log", "a", encoding="utf-8") as f:
                f.write("Dock started and waiting for trigger\n")
        else:
            # Persistent mode: just show the main window immediately
            helper.populate()
            win.present()
            with open("/tmp/wldock.log", "a", encoding="utf-8") as f:
                f.write("Dock started in persistent mode\n")

    app.connect("activate", on_activate)
    
    # Reconstruct argv for Gtk using only the unknown arguments (plus program name)
    # this allows Gtk to parse its own arguments if passed
    gtk_argv = [sys.argv[0]] + unknown
    app.run(gtk_argv)

if __name__ == "__main__":
    main()


