#!/usr/bin/env python3

"""
Copyright (C) Hadley Rich 2008 <hads@nice.net.nz>
based on main.c - with thanks to John Stowers

This is free software: you can redistribute it and/or modify it
under the terms of the GNU General Public License
as published by the Free Software Foundation; version 2.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; if not, see <http://www.gnu.org/licenses/>.
"""

import math
import random

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("OsmGpsMap", "1.0")

from gi.repository import (
    Gdk,
    GdkPixbuf,
    GLib,
    GObject,
    Gtk,
    OsmGpsMap as osmgpsmap,
)  # noqa

print(f"using {osmgpsmap} (version {osmgpsmap._version})")

assert osmgpsmap._version == "1.0"

# Timaru. DrawLayer paints a house here; click Home or start here to see it.
HOME_LAT = -44.39
HOME_LON = 171.25
HOME_ZOOM = 12


class DummyMapNoGpsPoint(osmgpsmap.Map):
    def do_draw_gps_point(self, cr):
        pass


GObject.type_register(DummyMapNoGpsPoint)


class DrawLayer(GObject.GObject, osmgpsmap.MapLayer):
    """Cairo overlay. The map passes its cairo_t; do not create a surface.

    For paths use track_add, for markers image_add. This class is the
    live-cairo case: draw in widget pixels after convert_geographic_to_screen.
    """

    def __init__(self):
        GObject.GObject.__init__(self)

    def do_draw(self, gpsmap, cr):
        pt = osmgpsmap.MapPoint.new_degrees(HOME_LAT, HOME_LON)
        x, y = gpsmap.convert_geographic_to_screen(pt)
        cr.set_source_rgba(1.0, 0.0, 0.0, 0.6)
        cr.move_to(x, y)
        cr.line_to(x + 12, y + 10)
        cr.line_to(x + 12, y + 24)
        cr.line_to(x - 12, y + 24)
        cr.line_to(x - 12, y + 10)
        cr.close_path()
        cr.fill()

    def do_render(self, gpsmap):
        # OSD caches bitmaps here. Geo overlays paint in do_draw instead.
        pass

    def do_busy(self):
        return False

    def do_button_press(self, gpsmap, event):
        return False


GObject.type_register(DrawLayer)


class UI(Gtk.Window):
    def __init__(self):
        Gtk.Window.__init__(self, type=Gtk.WindowType.TOPLEVEL)

        self.set_default_size(500, 500)
        self.connect("destroy", lambda x: Gtk.main_quit())
        self.set_title("OpenStreetMap GPS Mapper")

        self.vbox = Gtk.VBox(homogeneous=False, spacing=0)
        self.add(self.vbox)

        if 0:
            self.osm = DummyMapNoGpsPoint()
        else:
            self.osm = osmgpsmap.Map(user_agent="mapviewer.py")
        self.osm.set_property("map-source", osmgpsmap.MapSource_t.OPENSTREETMAP)
        self.marker_source = "poi.png"
        self._wire_map(self.osm)

        self.latlon_entry = Gtk.Entry()

        zoom_in_button = Gtk.Button.new_from_icon_name("zoom-in",
                                                       Gtk.IconSize.BUTTON)
        zoom_in_button.connect("clicked", self.zoom_in_clicked)
        zoom_out_button = Gtk.Button.new_from_icon_name("zoom-out",
                                                        Gtk.IconSize.BUTTON)
        zoom_out_button.connect("clicked", self.zoom_out_clicked)
        home_button = Gtk.Button.new_from_icon_name("go-home",
                                                    Gtk.IconSize.BUTTON)
        home_button.connect("clicked", self.home_clicked)
        cache_button = Gtk.Button(label="Cache")
        cache_button.connect("clicked", self.cache_clicked)

        self.vbox.pack_start(self.osm, True, True, 0)
        hbox = Gtk.HBox(homogeneous=False, spacing=0)
        hbox.pack_start(zoom_in_button, False, True, 0)
        hbox.pack_start(zoom_out_button, False, True, 0)
        hbox.pack_start(home_button, False, True, 0)
        hbox.pack_start(cache_button, False, True, 0)

        # add ability to test custom map URIs
        ex = Gtk.Expander(label="<b>Map Repository URI</b>")
        ex.props.use_markup = True
        vb = Gtk.VBox()
        self.repouri_entry = Gtk.Entry()
        self.repouri_entry.set_text(self.osm.props.repo_uri)
        self.image_format_entry = Gtk.Entry()
        self.image_format_entry.set_text(self.osm.props.image_format)

        lbl = Gtk.Label(
            label="""Enter an repository URL to fetch map tiles \
from in the box below. Special metacharacters may be included in this url

<i>Metacharacters:</i>
\t#X\tMax X location
\t#Y\tMax Y location
\t#Z\tMap zoom (0 = min zoom, fully zoomed out)
\t#S\tInverse zoom (max-zoom - #Z)
\t#Q\tQuadtree encoded tile (qrts)
\t#W\tQuadtree encoded tile (1234)
\t#U\tEncoding not implemented
\t#R\tRandom integer, 0-4"""
        )
        lbl.props.xalign = 0
        lbl.props.use_markup = True
        lbl.props.wrap = True

        ex.add(vb)
        vb.pack_start(lbl, False, True, 0)

        hb = Gtk.HBox()
        hb.pack_start(Gtk.Label(label="URI: "), False, True, 0)
        hb.pack_start(self.repouri_entry, True, True, 0)
        vb.pack_start(hb, False, True, 0)

        hb = Gtk.HBox()
        hb.pack_start(Gtk.Label(label="Image Format: "), False, True, 0)
        hb.pack_start(self.image_format_entry, True, True, 0)
        vb.pack_start(hb, False, True, 0)

        gobtn = Gtk.Button(label="Load Map URI")
        gobtn.connect("clicked", self.load_map_clicked)
        vb.pack_start(gobtn, False, True, 0)

        self.show_tooltips = False
        cb = Gtk.CheckButton(label="Show Location in Tooltips")
        cb.props.active = self.show_tooltips
        cb.connect("toggled", self.on_show_tooltips_toggled)
        self.vbox.pack_end(cb, False, True, 0)

        marker_box = Gtk.HBox(homogeneous=False, spacing=4)
        marker_box.pack_start(Gtk.Label(label="Marker image:"), False, True, 0)
        combo = Gtk.ComboBoxText()
        for choice in ("poi.png", "poi.jpg", "poi.ico", "poi.bmp", "Cairo star"):
            combo.append_text(choice)
        combo.set_active(0)
        combo.connect("changed", self.on_marker_source_changed)
        marker_box.pack_start(combo, False, True, 0)
        self.vbox.pack_end(marker_box, False, True, 0)

        cb = Gtk.CheckButton(label="Disable Cache")
        cb.props.active = False
        cb.connect("toggled", self.disable_cache_toggled)
        self.vbox.pack_end(cb, False, True, 0)

        self.vbox.pack_end(ex, False, True, 0)
        self.vbox.pack_end(self.latlon_entry, False, True, 0)
        self.vbox.pack_end(hbox, False, True, 0)

        GLib.timeout_add(500, self.print_tiles)

    def _wire_map(self, osm):
        self.osm = osm
        osm.layer_add(
            osmgpsmap.MapOsd(show_dpad=True,
                             show_zoom=True,
                             show_crosshair=True)
        )
        osm.layer_add(DrawLayer())
        osm.set_center_and_zoom(HOME_LAT, HOME_LON, HOME_ZOOM)
        # Stay put on gps_add so the blue blob is not under the OSD crosshair.
        osm.props.auto_center = False

        self.click_track = osmgpsmap.MapTrack()
        osm.track_add(self.click_track)
        self.last_image = None

        osm.connect("button_press_event", self.on_button_press)
        osm.connect("changed", self.on_map_change)

        osm.set_keyboard_shortcut(
            osmgpsmap.MapKey_t.FULLSCREEN, Gdk.keyval_from_name("F11")
        )
        osm.set_keyboard_shortcut(
            osmgpsmap.MapKey_t.UP, Gdk.keyval_from_name("Up")
        )
        osm.set_keyboard_shortcut(
            osmgpsmap.MapKey_t.DOWN, Gdk.keyval_from_name("Down")
        )
        osm.set_keyboard_shortcut(
            osmgpsmap.MapKey_t.LEFT, Gdk.keyval_from_name("Left")
        )
        osm.set_keyboard_shortcut(
            osmgpsmap.MapKey_t.RIGHT, Gdk.keyval_from_name("Right")
        )

        osm.props.has_tooltip = True
        osm.connect("query-tooltip", self.on_query_tooltip)

    def disable_cache_toggled(self, btn):
        if btn.props.active:
            self.osm.props.tile_cache = osmgpsmap.MAP_CACHE_DISABLED
        else:
            self.osm.props.tile_cache = osmgpsmap.MAP_CACHE_AUTO

    def on_show_tooltips_toggled(self, btn):
        self.show_tooltips = btn.props.active

    def on_marker_source_changed(self, combo):
        self.marker_source = combo.get_active_text() or "Cairo star"

    def load_map_clicked(self, button):
        uri = self.repouri_entry.get_text()
        format = self.image_format_entry.get_text()
        if uri and format:
            if self.osm:
                self.vbox.remove(self.osm)
                self.osm.destroy()
            try:
                osm = osmgpsmap.Map(
                    repo_uri=uri, image_format=format, user_agent="mapviewer.py"
                )
            except Exception as e:
                print("ERROR:", e)
                osm = osmgpsmap.Map(user_agent="mapviewer.py")
            self._wire_map(osm)
            self.vbox.pack_start(self.osm, True, True, 0)
            self.osm.show()

    def print_tiles(self):
        if self.osm.props.tiles_queued != 0:
            print(self.osm.props.tiles_queued, "tiles queued")
        return True

    def zoom_in_clicked(self, button):
        self.osm.set_zoom(self.osm.props.zoom + 1)

    def zoom_out_clicked(self, button):
        self.osm.set_zoom(self.osm.props.zoom - 1)

    def home_clicked(self, button):
        self.osm.set_center_and_zoom(HOME_LAT, HOME_LON, HOME_ZOOM)

    def on_query_tooltip(self, widget, x, y, keyboard_tip, tooltip, data=None):
        if keyboard_tip:
            return False

        if self.show_tooltips:
            # GI treats the MapPoint as an out-arg, so it is returned.
            p = self.osm.convert_screen_to_geographic(x, y)
            lat, lon = p.get_degrees()
            tooltip.set_markup(f"{lat:+.4f}, {lon:+.4f}")
            return True

        return False

    def cache_clicked(self, button):
        bbox = self.osm.get_bbox()
        self.osm.download_maps(
            *bbox,
            zoom_start=self.osm.props.zoom,
            zoom_end=self.osm.props.max_zoom
        )

    def on_map_change(self, osm):
        self.latlon_entry.set_text(
            f"Map Centre: latitude {self.osm.props.latitude} "
            f"longitude {self.osm.props.longitude}"
        )

    def on_button_press(self, osm, event):
        # Double-click: left GPS, middle image_add, right track_add.
        # Triple-click: middle remove last image, right clear the track.
        state = event.get_state()
        lat, lon = self.osm.get_event_location(event).get_degrees()

        # 2BUTTON_PRESS often has BUTTONn_MASK set; ignore those, keep Shift/Ctrl.
        mods = state & (
            Gdk.ModifierType.SHIFT_MASK
            | Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.MOD1_MASK
        )
        left = event.button == 1 and mods == 0
        middle = event.button == 2 or (
            event.button == 1 and state & Gdk.ModifierType.SHIFT_MASK
        )
        right = event.button == 3 or (
            event.button == 1 and state & Gdk.ModifierType.CONTROL_MASK
        )

        # work around binding bug with invalid variable name
        GDK_2BUTTON_PRESS = getattr(Gdk.EventType, "2BUTTON_PRESS")
        GDK_3BUTTON_PRESS = getattr(Gdk.EventType, "3BUTTON_PRESS")

        if event.type == GDK_3BUTTON_PRESS:
            if middle:
                if self.last_image is not None:
                    self.osm.image_remove(self.last_image)
                    self.last_image = None
            if right:
                self.osm.track_remove(self.click_track)
                self.click_track = osmgpsmap.MapTrack()
                self.osm.track_add(self.click_track)
        elif event.type == GDK_2BUTTON_PRESS:
            if left:
                self.osm.gps_add(lat, lon, heading=random.random() * 360)
            if middle:
                self.last_image = self.osm.image_add(
                    lat, lon, self._marker_pixbuf()
                )
            if right:
                pt = osmgpsmap.MapPoint.new_degrees(lat, lon)
                self.click_track.add_point(pt)

    def _marker_pixbuf(self):
        if self.marker_source != "Cairo star":
            try:
                return GdkPixbuf.Pixbuf.new_from_file_at_size(
                    self.marker_source, 24, 24
                )
            except GLib.Error as err:
                print(f"{self.marker_source}:", err)
        return self._star_pixbuf()

    def _star_pixbuf(self, size=24):
        # Programmatic image: cairo star -> pixbuf -> image_add.
        # Live cairo on the map is DrawLayer, not this.
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        cr = cairo.Context(surface)
        cx = cy = size / 2.0
        outer, inner = size / 2.0 - 1.0, size / 5.0
        for i in range(10):
            r = outer if i % 2 == 0 else inner
            ang = -math.pi / 2.0 + i * math.pi / 5.0
            x = cx + r * math.cos(ang)
            y = cy + r * math.sin(ang)
            if i == 0:
                cr.move_to(x, y)
            else:
                cr.line_to(x, y)
        cr.close_path()
        cr.set_source_rgb(1.0, 0.85, 0.0)
        cr.fill_preserve()
        cr.set_source_rgb(0.75, 0.45, 0.0)
        cr.set_line_width(1)
        cr.stroke()
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, size, size)


if __name__ == "__main__":
    u = UI()
    u.show_all()
    Gtk.main()
