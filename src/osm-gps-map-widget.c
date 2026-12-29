/* -*- Mode: C; indent-tabs-mode: nil; c-basic-offset: 4; tab-width: 4 -*- */
/* vim:set et sw=4 ts=4 */
/*
 * Copyright (C) 2013 John Stowers <john.stowers@gmail.com>
 * Copyright (C) Marcus Bauer 2008 <marcus.bauer@gmail.com>
 * Copyright (C) John Stowers 2009 <john.stowers@gmail.com>
 * Copyright (C) Till Harbaum 2009 <till@harbaum.org>
 *
 * Contributions by
 * Everaldo Canuto 2009 <everaldo.canuto@gmail.com>
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, see <http://www.gnu.org/licenses/>.
 */

/**
 * SECTION:osm-gps-map
 * @short_description: The map display widget
 * @stability: Stable
 * @include: osm-gps-map.h
 *
 * #OsmGpsMap is a widget for displaying a map, optionally overlaid with a
 * track(s) of GPS co-ordinates, images, points of interest or on screen display
 * controls. #OsmGpsMap downloads (and caches for offline use) map data from a
 * number of websites, including
 * <ulink url="http://www.openstreetmap.org"><citetitle>OpenStreetMap</citetitle></ulink>
 *
 * <example>
 *  <title>Showing a map</title>
 *  <programlisting>
 * int main (int argc, char **argv)
 * {
 *     g_thread_init(NULL);
 *     gtk_init (&argc, &argv);
 *
 *     GtkWidget *map = osm_gps_map_new ();
 *     GtkWidget *w = gtk_window_new (GTK_WINDOW_TOPLEVEL);
 *     gtk_container_add (GTK_CONTAINER(w), map);
 *     gtk_widget_show_all (w);
 *
 *     gtk_main ();
 *     return 0;
 * }
 *  </programlisting>
 * </example>
 *
 * #OsmGpsMap allows great flexibility in customizing how the map tiles are
 * cached, see #OsmGpsMap:tile-cache-base and #OsmGpsMap:tile-cache for more
 * information.
 *
 * A number of different map sources are supported, see #OsmGpsMapSource_t. The
 * default source, %OSM_GPS_MAP_SOURCE_OPENSTREETMAP always works. Other sources,
 * particular those from proprietary providers may work occasionally, and then
 * cease to work. To check if a source is supported for the given version of
 * this library, call osm_gps_map_source_is_valid().
 *
 * <example>
 *  <title>Map with custom source and cache dir</title>
 *  <programlisting>
 * int main (int argc, char **argv)
 * {
 *     g_thread_init(NULL);
 *     gtk_init (&argc, &argv);
 *     OsmGpsMapSource_t source = OSM_GPS_MAP_SOURCE_VIRTUAL_EARTH_SATELLITE;
 *
 *     if ( !osm_gps_map_source_is_valid(source) )
 *         return 1;
 *
 *     GtkWidget *map = g_object_new (OSM_TYPE_GPS_MAP,
 *                      "map-source", source,
 *                      "tile-cache", "/tmp/",
 *                       NULL);
 *     GtkWidget *w = gtk_window_new (GTK_WINDOW_TOPLEVEL);
 *     gtk_container_add (GTK_CONTAINER(w), map);
 *     gtk_widget_show_all (w);
 *
 *     gtk_main ();
 *     return 0;
 * }
 *  </programlisting>
 * </example>
 *
 * Finally, if you wish to use a custom map source not supported by #OsmGpsMap,
 * such as a custom map created with
 * <ulink url="http://www.cloudmade.com"><citetitle>CloudMade</citetitle></ulink>
 * then you can also pass a specially formatted string to #OsmGpsMap:repo-uri.
 *
 * <example>
 *  <title>Map using custom CloudMade map and on screen display</title>
 *  <programlisting>
 * int main (int argc, char **argv)
 * {
 *     g_thread_init(NULL);
 *     gtk_init (&argc, &argv);
 *     const gchar *cloudmate = "http://a.tile.cloudmade.com/YOUR_API_KEY/1/256/&num;Z/&num;X/&num;Y.png";
 *
 *     GtkWidget *map = g_object_new (OSM_TYPE_GPS_MAP,
 *                      "repo-uri", cloudmate,
 *                       NULL);
 *     OsmGpsMapOsd *osd = osm_gps_map_osd_new ();
 *     GtkWidget *w = gtk_window_new (GTK_WINDOW_TOPLEVEL);
 *     osm_gps_map_layer_add (OSM_GPS_MAP(map), OSM_GPS_MAP_LAYER(osd));
 *     gtk_container_add (GTK_CONTAINER(w), map);
 *     gtk_widget_show_all (w);
 *
 *     gtk_main ();
 *     return 0;
 * }
 *  </programlisting>
 * </example>
 **/

#include "config.h"

#include <fcntl.h>
#include <math.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <gdk/gdk.h>

#include <glib.h>
#include <glib/gstdio.h>
#include <glib/gprintf.h>
#include <libsoup/soup.h>

#include "converter.h"
#include "private.h"
#include "osm-gps-map-source.h"
#include "osm-gps-map-widget.h"
#include "osm-gps-map-compat.h"

#define ENABLE_DEBUG                (0)
#define EXTRA_BORDER                (0)
#define OSM_GPS_MAP_SCROLL_STEP     (10)
#define USER_AGENT                  "libosmgpsmap/" VERSION
#define MAX_DOWNLOAD_TILES          10000
#define MAX_REFRESH_ATTEMPTS        1024
#define OSMF_MIN_TILE_CACHE_EXPIRY  (7u * 24u * 60u * 60u)
#define DOT_RADIUS                  4.0

typedef struct {
    GHashTable *links;
    GHashTable *dup_links;
} OsmQueueIndex;

struct _OsmGpsMapPrivate
{
    GHashTable *tile_queue;
    GHashTable *missing_tiles;
    GHashTable *tile_cache;
    GHashTable *refresh_attempts;

    int map_zoom;
    int max_zoom;
    int min_zoom;

    int tile_zoom_offset;

    int map_x;
    int map_y;

    /* Controls auto centering the map when a new GPS position arrives */
    gfloat map_auto_center_threshold;

    /* Latitude and longitude of the center of the map, in radians */
    gfloat center_rlat;
    gfloat center_rlon;

    guint max_tile_cache_size;
    /* Incremented at each redraw */
    guint redraw_cycle;
    /* ID of the idle redraw operation */
    guint idle_map_redraw;
    guint redraw_retry_delay;

    //how we download tiles
    SoupSession *soup_session;
    char *proxy_uri;
    char *user_agent;

    //where downloaded tiles are cached
    char *tile_dir;
    char *tile_base_dir;
    char *cache_dir;
    guint tile_cache_expiry;

    //contains flags indicating the various special characters
    //the uri string contains, that will be replaced when calculating
    //the uri to download.
    OsmGpsMapSource_t map_source;
    char *repo_uri;
    char *image_format;
    int uri_format;

    //gps tracking state
    float gps_heading;

    OsmGpsMapPoint *gps;
    OsmGpsMapTrack *gps_track;
    gfloat gps_track_width;
    gboolean gps_track_used;

    //additional images or tracks added to the map
    GQueue tracks;
    GQueue images;
    GQueue polygons;
    OsmQueueIndex image_links;
    OsmQueueIndex track_links;
    OsmQueueIndex poly_links;
    GHashTable *poly_track_counts;
    GHashTable *connected_tracks;
    OsmQueueIndex layer_links;

    //Used for storing the joined tiles
    cairo_surface_t *pixmap;

    //The tile painted when one cannot be found
    GdkPixbuf *null_tile;

    //A list of OsmGpsMapLayer* layers, such as the OSD
    GQueue layers;
    guint layers_add_gen;

    //For tracking click and drag
    int drag_counter;
    int drag_mouse_dx;
    int drag_mouse_dy;
    int drag_start_mouse_x;
    int drag_start_mouse_y;
    int drag_start_map_x;
    int drag_start_map_y;
    int drag_limit;
    guint drag_expose_source;

    /* Properties for dragging and clicking a point. */
    OsmGpsMapPoint* drag_point;
    OsmGpsMapTrack* drag_track;

    /*
     * Last location where a click is received, so a click and move can be
     * distinguished from a click.
     */
    int clicked_x;
    int clicked_y;

    /* for customizing the redering of the gps track */
    int ui_gps_point_inner_radius;
    int ui_gps_point_outer_radius;

    /* For storing keybindings */
    guint keybindings[OSM_GPS_MAP_KEY_MAX];

    /* flags controlling which features are enabled */
    guint keybindings_enabled : 1;
    guint map_auto_download_enabled : 1;
    guint map_auto_center_enabled : 1;
    guint trip_history_record_enabled : 1;
    guint trip_history_show_enabled : 1;
    guint gps_point_enabled : 1;

    /* state flags */
    guint is_disposed : 1;
    guint is_constructed : 1;
    guint redraw_pending : 1;
    guint is_dragging : 1;
    guint is_button_down : 1;
    guint is_fullscreen : 1;
    guint is_google : 1;
    guint is_dragging_point : 1;
    guint is_clicked_point : 1;
    guint clicked_point_editable : 1;
    guint images_dirty : 1;
    guint osmf_expiry_warned : 1;
    guint is_osmf_known : 1;
    guint is_osmf : 1;
};

typedef struct
{
    GdkPixbuf *pixbuf;
    /* We keep track of the number of the redraw cycle this tile was last used,
     * so that osm_gps_map_purge_cache() can remove the older ones */
    guint redraw_cycle;
    guint expiry_check_cycle;
} OsmCachedTile;

typedef struct {
    /* The details of the tile to download */
    char *uri;
    char *request_uri;
    char *folder;
    char *filename;
    OsmGpsMap *map;
    /* whether to redraw the map when the tile arrives */
    gboolean redraw;
    /* whether this download is refreshing an existing on-disk cached tile */
    gboolean is_refresh;
} OsmTileDownload;

typedef struct {
    GCancellable *cancellable;
    int zoom;
    int x;
    int y;
    gboolean redraw;
    gboolean stale_cancelled;
    gboolean explicit;
    gboolean requeue;
} OsmTileQueueEntry;

enum
{
    PROP_0,
    PROP_AUTO_CENTER,
    PROP_RECORD_TRIP_HISTORY,
    PROP_SHOW_TRIP_HISTORY,
    PROP_AUTO_DOWNLOAD,
    PROP_REPO_URI,
    PROP_PROXY_URI,
    PROP_USER_AGENT,
    PROP_TILE_CACHE_DIR,
    PROP_TILE_CACHE_BASE_DIR,
    PROP_TILE_CACHE_EXPIRY,
    PROP_TILE_ZOOM_OFFSET,
    PROP_ZOOM,
    PROP_MAX_ZOOM,
    PROP_MIN_ZOOM,
    PROP_LATITUDE,
    PROP_LONGITUDE,
    PROP_MAP_X,
    PROP_MAP_Y,
    PROP_TILES_QUEUED,
    PROP_GPS_TRACK_WIDTH,
    PROP_GPS_POINT_R1,
    PROP_GPS_POINT_R2,
    PROP_MAP_SOURCE,
    PROP_IMAGE_FORMAT,
    PROP_DRAG_LIMIT,
    PROP_AUTO_CENTER_THRESHOLD,
    PROP_SHOW_GPS_POINT
};

G_DEFINE_TYPE_WITH_PRIVATE (OsmGpsMap, osm_gps_map, GTK_TYPE_DRAWING_AREA);

/*
 * Drawing function forward defintions
 */
static void     center_coord_update (OsmGpsMap *map);
static gchar    *replace_map_uri(OsmGpsMap *map, const gchar *uri, int zoom, int x, int y, gboolean random_shard);
static void     osm_gps_map_tile_download_complete (SoupSession *session, GAsyncResult *result, gpointer user_data);
static void     osm_gps_map_download_tile (OsmGpsMap *map, int zoom, int x, int y, gboolean redraw);
static void     osm_gps_map_download_tile_full (OsmGpsMap *map, int zoom, int x, int y, gboolean redraw, gboolean explicit, gboolean is_refresh);
static GdkPixbuf* osm_gps_map_render_tile_upscaled (OsmGpsMap *map, GdkPixbuf *tile, int tile_zoom, int zoom, int x, int y);
static void     on_image_changed (OsmGpsMapImage *image, GParamSpec *pspec, OsmGpsMap *map);
static gint     osm_gps_map_image_z_compare (gconstpointer item1, gconstpointer item2, gpointer user_data);
static void     osm_gps_map_clear_images (OsmGpsMap *map);

static void
cached_tile_free (OsmCachedTile *tile)
{
    g_object_unref (tile->pixbuf);
    g_free (tile);
}

static void
tile_queue_entry_free (OsmTileQueueEntry *entry)
{
    g_clear_object (&entry->cancellable);
    g_free (entry);
}

static gboolean
unref_in_idle (gpointer data)
{
    g_object_unref (data);
    return FALSE;
}

static gchar *
osm_gps_map_tile_filename (OsmGpsMapPrivate *priv, int zoom, int x, int y)
{
    return g_strdup_printf ("%s%c%d%c%d%c%d.%s",
                            priv->cache_dir, G_DIR_SEPARATOR,
                            zoom, G_DIR_SEPARATOR,
                            x, G_DIR_SEPARATOR,
                            y,
                            priv->image_format);
}

static gboolean
osm_gps_map_uri_is_osmf_tiles (OsmGpsMap *map, const char *uri)
{
    gchar *expanded;
    GUri *parsed;
    const char *host;
    gsize host_len;
    const char osmf_host[] = "tile.openstreetmap.org";
    const gsize osmf_len = sizeof (osmf_host) - 1;
    gboolean match = FALSE;

    if (!uri)
        return FALSE;

    /* Expand template tokens (e.g. #R, #Z/#X/#Y) and parse with GUri so
     * percent-encoding, fragments, userinfo, and ports match libsoup. */
    expanded = replace_map_uri (map, uri, 0, 0, 0, FALSE);
    parsed = g_uri_parse (expanded, G_URI_FLAGS_PARSE_RELAXED, NULL);
    g_free (expanded);

    if (!parsed)
        return FALSE;

    host = g_uri_get_host (parsed);
    if (host) {
        host_len = strlen (host);
        while (host_len > 0 && host[host_len - 1] == '.')
            host_len--;

        if (host_len == osmf_len)
            match = (g_ascii_strncasecmp (host, osmf_host, osmf_len) == 0);
        else if (host_len > osmf_len && host[host_len - osmf_len - 1] == '.')
            match = (g_ascii_strncasecmp (host + host_len - osmf_len, osmf_host, osmf_len) == 0);
    }

    g_uri_unref (parsed);
    return match;
}

static guint
osm_gps_map_effective_tile_cache_expiry (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    guint expiry = priv->tile_cache_expiry;

    if (expiry == 0)
        return 0;

    if (expiry < OSMF_MIN_TILE_CACHE_EXPIRY) {
        if (!priv->is_osmf_known) {
            priv->is_osmf = osm_gps_map_uri_is_osmf_tiles (map, priv->repo_uri);
            priv->is_osmf_known = TRUE;
        }
        if (priv->is_osmf) {
            const char *debug_env = g_getenv ("OSMGPSMAP_DEBUG_TILE_EXPIRY");
            if (debug_env && g_strcmp0 (debug_env, "1") == 0)
                return expiry;

            if (!priv->osmf_expiry_warned) {
                g_warning ("Clamping tile-cache-expiry from %u to %u seconds (7 days) "
                           "for tile.openstreetmap.org per OSMF tile usage policy",
                           expiry, OSMF_MIN_TILE_CACHE_EXPIRY);
                priv->osmf_expiry_warned = TRUE;
            }
            return OSMF_MIN_TILE_CACHE_EXPIRY;
        }
    }

    return expiry;
}

static gboolean
osm_gps_map_tile_file_is_stale (const char *filename, guint expiry, gint64 now_sec)
{
    GStatBuf st;

    if (expiry == 0 || !filename)
        return FALSE;

    if (g_stat (filename, &st) != 0)
        return FALSE;

    if ((gint64)st.st_mtime > now_sec)
        return FALSE;

    return (guint64)(now_sec - (gint64)st.st_mtime) >= (guint64)expiry;
}

static gboolean
osm_gps_map_tile_file_needs_download (const char *filename, guint expiry, gint64 now_sec,
                                      gboolean *exists_out)
{
    GStatBuf st;

    if (g_stat (filename, &st) != 0) {
        if (exists_out)
            *exists_out = FALSE;
        return TRUE;
    }

    if (exists_out)
        *exists_out = TRUE;

    if (expiry == 0)
        return FALSE;

    if ((gint64)st.st_mtime > now_sec)
        return FALSE;

    return (guint64)(now_sec - (gint64)st.st_mtime) >= (guint64)expiry;
}

static gboolean
osm_gps_map_tile_pixbuf_is_valid (GdkPixbuf *pixbuf)
{
    return pixbuf != NULL &&
           gdk_pixbuf_get_width (pixbuf) == TILESIZE &&
           gdk_pixbuf_get_height (pixbuf) == TILESIZE;
}

static GdkPixbuf *
osm_gps_map_decode_tile_bytes (GBytes *body)
{
    GdkPixbufLoader *loader;
    GdkPixbuf *pixbuf = NULL;
    gsize size = 0;
    const guchar *data;
    gboolean write_ok;
    gboolean close_ok;

    if (!body)
        return NULL;

    data = g_bytes_get_data (body, &size);
    if (!data || size == 0)
        return NULL;

    /* GdkPixbufLoader can accept truncated PNG/JPEG payloads; verify framing first. */
    if (size >= 8 && memcmp (data, "\x89PNG\r\n\x1a\n", 8) == 0) {
        gsize pos = 8;
        gboolean found_iend = FALSE;
        while (pos + 12 <= size) {
            guint32 chunk_len = ((guint32)data[pos] << 24) |
                                ((guint32)data[pos + 1] << 16) |
                                ((guint32)data[pos + 2] << 8) |
                                (guint32)data[pos + 3];
            if (chunk_len > size - pos - 12) {
                g_warning ("Error: Decoding of image failed");
                return NULL;
            }
            if (memcmp (data + pos + 4, "IEND", 4) == 0) {
                found_iend = TRUE;
                break;
            }
            pos += (gsize)chunk_len + 12;
        }
        if (!found_iend) {
            g_warning ("Error: Decoding of image failed");
            return NULL;
        }
    } else if (size >= 2 && data[0] == 0xFF && data[1] == 0xD8) {
        if (size < 4 || data[size - 2] != 0xFF || data[size - 1] != 0xD9) {
            g_warning ("Error: Decoding of image failed");
            return NULL;
        }
    }

    loader = gdk_pixbuf_loader_new ();
    if (!loader)
        return NULL;

    write_ok = gdk_pixbuf_loader_write (loader, data, size, NULL);
    close_ok = gdk_pixbuf_loader_close (loader, NULL);
    if (write_ok && close_ok) {
        pixbuf = gdk_pixbuf_loader_get_pixbuf (loader);
        if (pixbuf) {
            if (osm_gps_map_tile_pixbuf_is_valid (pixbuf)) {
                g_object_ref (pixbuf);
            } else {
                g_warning ("Error: Decoded tile has invalid size %dx%d (expected %dx%d)",
                           gdk_pixbuf_get_width (pixbuf),
                           gdk_pixbuf_get_height (pixbuf),
                           TILESIZE, TILESIZE);
                pixbuf = NULL;
            }
        }
    } else {
        g_warning ("Error: Decoding of image failed");
    }

    g_object_unref (loader);
    return pixbuf;
}

typedef struct {
    gint64 now_sec;
    guint expiry;
} RefreshPruneCtx;

static gboolean
refresh_attempt_is_expired (gpointer key, gpointer value, gpointer user_data)
{
    const gint64 *last = value;
    const RefreshPruneCtx *ctx = user_data;

    return ctx->now_sec < *last ||
           (guint64)(ctx->now_sec - *last) >= (guint64)ctx->expiry;
}

static void
osm_gps_map_record_refresh_attempt (OsmGpsMapPrivate *priv, const char *path,
                                    guint expiry, gint64 now_sec)
{
    gint64 *ts;

    if (g_hash_table_size (priv->refresh_attempts) >= MAX_REFRESH_ATTEMPTS &&
        !g_hash_table_contains (priv->refresh_attempts, path)) {
        RefreshPruneCtx ctx = { now_sec, expiry };
        g_hash_table_foreach_remove (priv->refresh_attempts,
                                     refresh_attempt_is_expired, &ctx);
        if (g_hash_table_size (priv->refresh_attempts) >= MAX_REFRESH_ATTEMPTS) {
            GHashTableIter iter;
            gpointer key, value;
            gpointer oldest_key = NULL;
            gint64 oldest_ts = G_MAXINT64;

            g_hash_table_iter_init (&iter, priv->refresh_attempts);
            while (g_hash_table_iter_next (&iter, &key, &value)) {
                gint64 entry_ts = *(const gint64 *)value;
                if (!oldest_key || entry_ts < oldest_ts) {
                    oldest_ts = entry_ts;
                    oldest_key = key;
                }
            }
            if (oldest_key)
                g_hash_table_remove (priv->refresh_attempts, oldest_key);
        }
    }

    ts = g_new (gint64, 1);
    *ts = now_sec;
    g_hash_table_replace (priv->refresh_attempts, g_strdup (path), ts);
}

static gboolean
osm_gps_map_refresh_is_throttled (OsmGpsMapPrivate *priv, const char *path,
                                  guint expiry, gint64 now_sec)
{
    gint64 *last = g_hash_table_lookup (priv->refresh_attempts, path);
    if (!last)
        return FALSE;
    if (now_sec < *last || (guint64)(now_sec - *last) >= (guint64)expiry) {
        g_hash_table_remove (priv->refresh_attempts, path);
        return FALSE;
    }
    return TRUE;
}

static void
map_convert_coords_to_quadtree_string(OsmGpsMap *map, gint x, gint y, gint zoomlevel,
                                      gchar *buffer, const gchar initial,
                                      const gchar *const quadrant)
{
    gchar *ptr = buffer;
    gint n;

    if (initial)
        *ptr++ = initial;

    for(n = zoomlevel-1; n >= 0; n--)
    {
        gint xbit = (x >> n) & 1;
        gint ybit = (y >> n) & 1;
        *ptr++ = quadrant[xbit + 2 * ybit];
    }

    *ptr++ = '\0';
}


static void
inspect_map_uri(OsmGpsMapPrivate *priv)
{
    priv->uri_format = 0;
    priv->is_google = FALSE;

    if (g_strrstr(priv->repo_uri, URI_MARKER_X))
        priv->uri_format |= URI_HAS_X;

    if (g_strrstr(priv->repo_uri, URI_MARKER_Y))
        priv->uri_format |= URI_HAS_Y;

    if (g_strrstr(priv->repo_uri, URI_MARKER_Z))
        priv->uri_format |= URI_HAS_Z;

    if (g_strrstr(priv->repo_uri, URI_MARKER_S))
        priv->uri_format |= URI_HAS_S;

    if (g_strrstr(priv->repo_uri, URI_MARKER_Q))
        priv->uri_format |= URI_HAS_Q;

    if (g_strrstr(priv->repo_uri, URI_MARKER_Q0))
        priv->uri_format |= URI_HAS_Q0;

    if (g_strrstr(priv->repo_uri, URI_MARKER_YS))
        priv->uri_format |= URI_HAS_YS;

    if (g_strrstr(priv->repo_uri, URI_MARKER_R))
        priv->uri_format |= URI_HAS_R;

    if (g_strrstr(priv->repo_uri, "google.com"))
        priv->is_google = TRUE;

    g_debug("URI Format: 0x%X (google: %X)", priv->uri_format, priv->is_google);

}

static gchar *
replace_map_uri(OsmGpsMap *map, const gchar *uri, int zoom, int x, int y, gboolean random_shard)
{
    OsmGpsMapPrivate *priv = map->priv;
    GString *url = g_string_new (uri);
    char s[16];
    char location[22];

    if (priv->uri_format & URI_HAS_X) {
        g_snprintf (s, sizeof (s), "%d", x);
        g_string_replace (url, URI_MARKER_X, s, 0);
    }
    if (priv->uri_format & URI_HAS_Y) {
        g_snprintf (s, sizeof (s), "%d", y);
        g_string_replace (url, URI_MARKER_Y, s, 0);
    }
    if (priv->uri_format & URI_HAS_Z) {
        g_snprintf (s, sizeof (s), "%d", zoom);
        g_string_replace (url, URI_MARKER_Z, s, 0);
    }
    if (priv->uri_format & URI_HAS_S) {
        g_snprintf (s, sizeof (s), "%d", priv->max_zoom - zoom);
        g_string_replace (url, URI_MARKER_S, s, 0);
    }
    if (priv->uri_format & URI_HAS_Q) {
        map_convert_coords_to_quadtree_string (map, x, y, zoom, location, 't', "qrts");
        g_string_replace (url, URI_MARKER_Q, location, 0);
    }
    if (priv->uri_format & URI_HAS_Q0) {
        map_convert_coords_to_quadtree_string (map, x, y, zoom, location, '\0', "0123");
        g_string_replace (url, URI_MARKER_Q0, location, 0);
    }
    if (priv->uri_format & URI_HAS_YS)
        g_warning ("FOUND " URI_MARKER_YS " NOT IMPLEMENTED");
    if (priv->uri_format & URI_HAS_R) {
        g_snprintf (s, sizeof (s), "%d", random_shard ? g_random_int_range (0, 4) : 0);
        g_string_replace (url, URI_MARKER_R, s, 0);
    }

    return g_string_free (url, FALSE);
}

static void
my_log_handler (const gchar * log_domain, GLogLevelFlags log_level, const gchar * message, gpointer user_data)
{
    if (!(log_level & G_LOG_LEVEL_DEBUG) || ENABLE_DEBUG)
        g_log_default_handler (log_domain, log_level, message, user_data);
}

static float
osm_gps_map_get_scale_at_point(int zoom, float rlat, float rlon)
{
    /* world at zoom 1 == 512 pixels */
    return cos(rlat) * M_PI * OSM_EQ_RADIUS / (1<<(7+zoom));
}

static void
queue_clear_gobjects (GQueue *q)
{
    GList *head = q->head;
    g_queue_init (q);
    g_list_free_full (head, g_object_unref);
}

static void
viewport_rlat_bounds (int zoom, gint64 world_px, gint64 y_top, gint64 y_bot,
                      float *min_rlat, float *max_rlat)
{
    if (y_bot <= 0 || y_top >= world_px) {
        *min_rlat = -G_MAXFLOAT;
        *max_rlat = G_MAXFLOAT;
        return;
    }
    *max_rlat = (y_top <= 0) ? G_MAXFLOAT : pixel2lat (zoom, (int)y_top);
    *min_rlat = (y_bot >= world_px) ? -G_MAXFLOAT : pixel2lat (zoom, (int)y_bot);
}

static gpointer
copy_ref_gobject (gconstpointer src, gpointer data)
{
    return g_object_ref ((gpointer)src);
}

static GList *
layers_snapshot (OsmGpsMapPrivate *priv)
{
    return g_list_copy_deep (priv->layers.head, copy_ref_gobject, NULL);
}

static gboolean
layers_has_added (GQueue *live, GList *snapshot)
{
    GHashTable *seen = g_hash_table_new (NULL, NULL);
    gboolean added = FALSE;
    for (GList *l = snapshot; l != NULL; l = l->next)
        g_hash_table_add (seen, l->data);
    for (GList *l = live->head; l != NULL; l = l->next) {
        if (!g_hash_table_contains (seen, l->data)) {
            added = TRUE;
            break;
        }
    }
    g_hash_table_destroy (seen);
    return added;
}

static void
free_dup_queue (gpointer data)
{
    g_queue_free (data);
}

static inline void
queue_index_init (OsmQueueIndex *idx)
{
    idx->links = g_hash_table_new (NULL, NULL);
    idx->dup_links = NULL;
}

static inline void
queue_index_clear (OsmQueueIndex *idx)
{
    if (idx->links)
        g_hash_table_remove_all (idx->links);
    if (idx->dup_links)
        g_hash_table_remove_all (idx->dup_links);
}

static inline void
queue_index_destroy (OsmQueueIndex *idx)
{
    g_clear_pointer (&idx->links, g_hash_table_destroy);
    g_clear_pointer (&idx->dup_links, g_hash_table_destroy);
}

static inline gboolean
queue_index_contains (const OsmQueueIndex *idx, gconstpointer item)
{
    return idx->links && g_hash_table_contains (idx->links, item);
}

static inline int
queue_index_count (const OsmQueueIndex *idx, gconstpointer item)
{
    gpointer link = idx->links ? g_hash_table_lookup (idx->links, item) : NULL;
    if (!link)
        return 0;
    if (link != GINT_TO_POINTER (1))
        return 1;
    GQueue *dq = idx->dup_links ? g_hash_table_lookup (idx->dup_links, item) : NULL;
    return dq ? (int)dq->length : 0;
}

static void
queue_index_add (GQueue *q, OsmQueueIndex *idx, gpointer item)
{
    g_queue_push_tail (q, item);
    if (!idx->links)
        return;
    gpointer existing = g_hash_table_lookup (idx->links, item);
    if (!existing) {
        g_hash_table_insert (idx->links, item, q->tail);
    } else if (existing != GINT_TO_POINTER (1)) {
        GQueue *dq = g_queue_new ();
        if (!idx->dup_links)
            idx->dup_links = g_hash_table_new_full (NULL, NULL, NULL, free_dup_queue);
        g_queue_push_tail (dq, existing);
        g_queue_push_tail (dq, q->tail);
        g_hash_table_insert (idx->dup_links, item, dq);
        g_hash_table_insert (idx->links, item, GINT_TO_POINTER (1));
    } else {
        GQueue *dq = idx->dup_links ? g_hash_table_lookup (idx->dup_links, item) : NULL;
        if (dq)
            g_queue_push_tail (dq, q->tail);
    }
}

static gboolean
queue_index_remove (GQueue *q, OsmQueueIndex *idx, gpointer item, gboolean *still_present)
{
    GList *link = idx->links ? g_hash_table_lookup (idx->links, item) : NULL;
    if (!link)
        return FALSE;
    if (link == GINT_TO_POINTER (1)) {
        GQueue *dq = idx->dup_links ? g_hash_table_lookup (idx->dup_links, item) : NULL;
        link = dq ? g_queue_pop_head (dq) : NULL;
        if (!link) {
            g_hash_table_remove (idx->links, item);
            if (idx->dup_links)
                g_hash_table_remove (idx->dup_links, item);
            return FALSE;
        }
        g_queue_delete_link (q, link);
        if (dq->length == 1) {
            g_hash_table_insert (idx->links, item, g_queue_pop_head (dq));
            g_hash_table_remove (idx->dup_links, item);
            if (still_present) *still_present = TRUE;
        } else if (dq->length == 0) {
            g_hash_table_remove (idx->links, item);
            g_hash_table_remove (idx->dup_links, item);
            if (still_present) *still_present = FALSE;
        } else if (still_present) {
            *still_present = TRUE;
        }
        return TRUE;
    }
    g_queue_delete_link (q, link);
    g_hash_table_remove (idx->links, item);
    if (still_present) *still_present = FALSE;
    return TRUE;
}

static void
draw_white_rectangle(cairo_t *cr, double x, double y, double width, double height)
{
    cairo_save (cr);
    cairo_set_source_rgb (cr, 1, 1, 1);
    cairo_rectangle (cr, x, y, width, height);
    cairo_fill (cr);
    cairo_restore (cr);
}

static inline int
floor_div_pow2 (int a, int shift)
{
    int d = 1 << shift;
    int q = a / d;
    if (a < 0 && (a % d) != 0)
        q--;
    return q;
}

static inline int
wrap_mod (int a, int n)
{
    int r = a % n;
    return (r < 0) ? (r + n) : r;
}

static inline gint64
wrap_mod_i64 (gint64 a, gint64 n)
{
    gint64 r = a % n;
    return (r < 0) ? (r + n) : r;
}

static inline int
world_width_px (int zoom)
{
    return TILESIZE * (1 << zoom);
}

static inline int
osm_gps_map_bound_map_x (OsmGpsMapPrivate *priv, gint64 map_x)
{
    /* Keep priv->map_x well inside 32-bit gint during repeated high-zoom panning
     * without shifting small positions that drag/scroll callers compare directly. */
    const gint64 limit = G_MAXINT / 2;
    if (map_x > limit || map_x < -limit)
        return (int)wrap_mod_i64 (map_x, world_width_px (priv->map_zoom));
    return (int)map_x;
}

static float
wrap_rlon (double rlon)
{
    const double pi_f = (double)(float)M_PI;

    if (!isfinite (rlon))
        return (float)rlon;

    /* Tolerance to (float)M_PI avoids sign-flipping float-rounded +-180 deg. */
    if (rlon > pi_f || rlon < -pi_f) {
        rlon = fmod (rlon + M_PI, 2.0 * M_PI);
        if (rlon < 0.0)
            rlon += 2.0 * M_PI;
        rlon -= M_PI;
    }
    return (float)CLAMP (rlon, -M_PI, M_PI);
}

static float
pixel2lon_wrapped (int zoom, gint64 pixel_x)
{
    gint64 world_px = world_width_px (zoom);

    /* Preserve exact 0 -> -180 deg and world_px -> +180 deg endpoints. */
    if (pixel_x < 0 || pixel_x > world_px)
        pixel_x = wrap_mod_i64 (pixel_x, world_px);
    return pixel2lon (zoom, (int)pixel_x);
}

static inline gint64
wrap_dx_i64 (gint64 dx, gint64 world_px)
{
    if (dx > world_px / 2 || dx < -world_px / 2) {
        dx %= world_px;
        if (dx > world_px / 2)
            dx -= world_px;
        else if (dx < -world_px / 2)
            dx += world_px;
    }
    return dx;
}

static inline gint64
osm_gps_map_lon_to_screen_x (OsmGpsMap *map, float rlon, gint64 map_x0,
                             gint64 center_x, gint64 world_px)
{
    gint64 x = (gint64)lon2pixel (map->priv->map_zoom, rlon) - map_x0;
    return center_x + wrap_dx_i64 (x - center_x, world_px);
}

static gint64
osm_gps_map_polygon_shift_x (OsmGpsMap *map, GSList *points,
                             gint64 map_x0, gint64 center_x, gint64 world_px)
{
    GSList *pt;
    gint64 prev_px = 0, min_px = 0, max_px = 0;
    gint64 screen_mid, wrapped_mid;

    for (pt = points; pt != NULL; pt = pt->next) {
        OsmGpsMapPoint *tp = pt->data;
        gint64 px = (gint64)lon2pixel (map->priv->map_zoom, tp->rlon);
        if (pt == points) {
            prev_px = min_px = max_px = px;
        } else {
            px = prev_px + wrap_dx_i64 (px - prev_px, world_px);
            prev_px = px;
            if (px < min_px) min_px = px;
            if (px > max_px) max_px = px;
        }
    }
    screen_mid = (min_px + max_px) / 2 - map_x0;
    wrapped_mid = center_x + wrap_dx_i64 (screen_mid - center_x, world_px);
    return wrapped_mid - screen_mid;
}

static void
osm_gps_map_draw_gps_point (OsmGpsMap *map, cairo_t *cr);

static void
osm_gps_map_print_images (OsmGpsMap *map, cairo_t *cr)
{
    GList *list;
    GtkAllocation allocation;
    int map_y0, view_w, view_h, cur_pad = 256;
    gint64 map_x0, center_x, world_px;
    float max_rlat, min_rlat;
    OsmGpsMapImage *last_culled = NULL;
    const OsmGpsMapPoint *last_culled_pt = NULL;
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->images_dirty) {
        g_queue_sort (&priv->images, osm_gps_map_image_z_compare, NULL);
        priv->images_dirty = FALSE;
    }

    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    world_px = world_width_px (priv->map_zoom);
    map_x0 = (gint64)priv->map_x - EXTRA_BORDER;
    map_y0 = priv->map_y - EXTRA_BORDER;
    center_x = (gint64)allocation.width / 2 + EXTRA_BORDER;
    view_w = allocation.width + EXTRA_BORDER * 2;
    view_h = allocation.height + EXTRA_BORDER * 2;
    viewport_rlat_bounds (priv->map_zoom, world_px,
                          (gint64)map_y0 - cur_pad - 256,
                          (gint64)map_y0 + view_h + cur_pad + 256,
                          &min_rlat, &max_rlat);

    for (list = priv->images.head; list != NULL; list = list->next) {
        GdkRectangle loc;
        OsmGpsMapImage *im = (OsmGpsMapImage *)list->data;
        const OsmGpsMapPoint *pt = osm_gps_map_image_get_point (im);
        int pad;

        if (!pt)
            continue;
        pad = _osm_gps_map_image_max_pad (im);
        if (pad < 0)
            continue;
        if (pad > cur_pad) {
            cur_pad = pad;
            viewport_rlat_bounds (priv->map_zoom, world_px,
                                  (gint64)map_y0 - cur_pad - 256,
                                  (gint64)map_y0 + view_h + cur_pad + 256,
                                  &min_rlat, &max_rlat);
        }
        if (pt->rlat > max_rlat || pt->rlat < min_rlat) {
            last_culled = im;
            last_culled_pt = pt;
            continue;
        }

        loc.x = (int)osm_gps_map_lon_to_screen_x (map, pt->rlon, map_x0, center_x, world_px);
        if (loc.x < -pad || loc.x > view_w + pad) {
            last_culled = im;
            last_culled_pt = pt;
            continue;
        }
        loc.y = lat2pixel (priv->map_zoom, pt->rlat) - map_y0;
        if (loc.y < -pad || loc.y > view_h + pad) {
            last_culled = im;
            last_culled_pt = pt;
            continue;
        }
        last_culled = NULL;
        osm_gps_map_image_draw (im, cr, &loc);
    }

    if (last_culled && priv->gps_track_used && priv->gps_point_enabled) {
        OsmGpsMapClass *klass = OSM_GPS_MAP_GET_CLASS (map);
        if (klass->draw_gps_point && klass->draw_gps_point != osm_gps_map_draw_gps_point) {
            GdkRectangle loc;
            loc.x = (int)osm_gps_map_lon_to_screen_x (map, last_culled_pt->rlon, map_x0, center_x, world_px);
            loc.y = lat2pixel (priv->map_zoom, last_culled_pt->rlat) - map_y0;
            osm_gps_map_image_draw (last_culled, cr, &loc);
        }
    }
}

static void
osm_gps_map_draw_gps_point (OsmGpsMap *map, cairo_t *cr)
{
    OsmGpsMapPrivate *priv = map->priv;
    GtkAllocation allocation;
    int map_y0;
    int x, y;
    int r, r2, mr;
    gint64 map_x0, center_x, world_px;

    r = priv->ui_gps_point_inner_radius;
    r2 = priv->ui_gps_point_outer_radius;
    mr = MAX(3*r,r2);
    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    world_px = world_width_px (priv->map_zoom);
    map_x0 = (gint64)priv->map_x - EXTRA_BORDER;
    map_y0 = priv->map_y - EXTRA_BORDER;
    center_x = (gint64)allocation.width / 2 + EXTRA_BORDER;
    x = (int)osm_gps_map_lon_to_screen_x (map, priv->gps->rlon, map_x0, center_x, world_px);
    y = lat2pixel(priv->map_zoom, priv->gps->rlat) - map_y0;

    /* draw transparent area */
    if (r2 > 0) {
        cairo_set_line_width (cr, 1.5);
        cairo_set_source_rgba (cr, 0.75, 0.75, 0.75, 0.4);
        cairo_arc (cr, x, y, r2, 0, 2 * M_PI);
        cairo_fill (cr);
        /* draw transparent area border */
        cairo_set_source_rgba (cr, 0.55, 0.55, 0.55, 0.4);
        cairo_arc (cr, x, y, r2, 0, 2 * M_PI);
        cairo_stroke(cr);
    }

    /* draw ball gradient */
    if (r > 0) {
        cairo_pattern_t *pat;
        /* draw direction arrow */
        if(!isnan(priv->gps_heading)) {
            cairo_move_to (cr, x-r*cos(priv->gps_heading), y-r*sin(priv->gps_heading));
            cairo_line_to (cr, x+3*r*sin(priv->gps_heading), y-3*r*cos(priv->gps_heading));
            cairo_line_to (cr, x+r*cos(priv->gps_heading), y+r*sin(priv->gps_heading));
            cairo_close_path (cr);

            cairo_set_source_rgba (cr, 0.3, 0.3, 1.0, 0.5);
            cairo_fill_preserve (cr);

            cairo_set_line_width (cr, 1.0);
            cairo_set_source_rgba (cr, 0.0, 0.0, 0.0, 0.5);
            cairo_stroke(cr);
        }

        pat = cairo_pattern_create_radial (x-(r/5), y-(r/5), (r/5), x,  y, r);
        cairo_pattern_add_color_stop_rgba (pat, 0, 1, 1, 1, 1.0);
        cairo_pattern_add_color_stop_rgba (pat, 1, 0, 0, 1, 1.0);
        cairo_set_source (cr, pat);
        cairo_arc (cr, x, y, r, 0, 2 * M_PI);
        cairo_fill (cr);
        cairo_pattern_destroy (pat);
        /* draw ball border */
        cairo_set_line_width (cr, 1.0);
        cairo_set_source_rgba (cr, 0.0, 0.0, 0.0, 1.0);
        cairo_arc (cr, x, y, r, 0, 2 * M_PI);
        cairo_stroke(cr);
    }

    gtk_widget_queue_draw_area (GTK_WIDGET(map),
                                x-mr,
                                y-mr,
                                mr*2,
                                mr*2);
}

static void
osm_gps_map_blit_tile(OsmGpsMap *map, GdkPixbuf *pixbuf, cairo_t *cr, int offset_x, int offset_y,
                      int tile_zoom, int target_x, int target_y)
{
    OsmGpsMapPrivate *priv = map->priv;
    int target_zoom = priv->map_zoom;

    if (tile_zoom == target_zoom) {
        g_debug("Blit @ %d,%d", offset_x,offset_y);
        /* draw pixbuf */
        gdk_cairo_set_source_pixbuf (cr, pixbuf, offset_x, offset_y);
        cairo_paint (cr);
    } else {
        /* get an upscaled version of the pixbuf */
        GdkPixbuf *pixmap_scaled = osm_gps_map_render_tile_upscaled (
                                            map, pixbuf, tile_zoom,
                                            target_zoom, target_x, target_y);

        if (pixmap_scaled) {
            osm_gps_map_blit_tile (map, pixmap_scaled, cr, offset_x, offset_y,
                                   target_zoom, target_x, target_y);
            g_object_unref (pixmap_scaled);
        } else {
            draw_white_rectangle (cr, offset_x, offset_y, TILESIZE, TILESIZE);
        }
    }
}

static void
osm_gps_map_tile_download_complete (SoupSession *session, GAsyncResult *result, gpointer user_data)
{
    OsmTileDownload *dl = (OsmTileDownload *)user_data;
    OsmGpsMap *map = OSM_GPS_MAP(dl->map);
    OsmGpsMapPrivate *priv = map->priv;
    gboolean file_saved = FALSE;

    GError *error = NULL;
    SoupMessage *msg = soup_session_get_async_result_message(session, result);
    SoupStatus soup_status = msg ? soup_message_get_status(msg) : 0;
    GBytes *body = soup_session_send_and_read_finish (session, result, &error);

    if (!priv->is_disposed && body && SOUP_STATUS_IS_SUCCESSFUL (soup_status)) {
        GdkPixbuf *pixbuf;
        /* the viewport may have requested this tile after the download
         * started; use the queue entry's current preference */
        OsmTileQueueEntry *entry = g_hash_table_lookup (priv->tile_queue, dl->uri);
        if (entry)
            dl->redraw = entry->redraw;

        /* Decode before writing to disk so a corrupt HTTP 200 cannot overwrite
         * an existing valid cached tile. */
        pixbuf = osm_gps_map_decode_tile_bytes (body);

        if (G_LIKELY (pixbuf)) {
            if (priv->cache_dir && dl->filename) {
                if (g_mkdir_with_parents (dl->folder, 0700) == 0) {
                    gsize size = 0;
                    const char *data = g_bytes_get_data (body, &size);
                    if (size <= (gsize)G_MAXSSIZE &&
                        g_file_set_contents (dl->filename, data, (gssize)size, NULL)) {
                        file_saved = TRUE;
                        g_debug ("Wrote %"G_GSIZE_FORMAT" bytes to %s", size, dl->filename);
                    } else {
                        g_warning ("Error writing tile to cache: %s", dl->filename);
                    }
                } else {
                    g_warning ("Error creating tile download directory: %s", dl->folder);
                }
            }

            if (dl->redraw) {
                OsmCachedTile *tile = g_new0 (OsmCachedTile, 1);
                tile->pixbuf = pixbuf;
                tile->redraw_cycle = priv->redraw_cycle;
                /* Clear retry throttle only when the disk file was actually updated
                 * (or when disk caching is disabled); keep it on write failure so an
                 * unwritable cache cannot loop redraws into downloads. */
                if (dl->filename && (!priv->cache_dir || file_saved))
                    g_hash_table_remove (priv->refresh_attempts, dl->filename);
                /* if the tile is already in the cache (it could be one
                 * rendered from another zoom level), it will be
                 * overwritten */
                g_hash_table_insert (priv->tile_cache, dl->filename, tile);
                /* NULL-ify dl->filename so that it won't be freed, as
                 * we are using it as a key in the hash table */
                dl->filename = NULL;
                osm_gps_map_map_redraw_idle (map);
            } else {
                g_object_unref (pixbuf);
                if (file_saved && dl->filename) {
                    /* Prefetch replaced the on-disk tile; drop any stale RAM copy */
                    g_hash_table_remove (priv->tile_cache, dl->filename);
                    g_hash_table_remove (priv->refresh_attempts, dl->filename);
                }
            }
        } else if (!dl->is_refresh) {
            /* Avoid re-requesting an undecodable HTTP 200 tile on every redraw */
            g_hash_table_insert (priv->missing_tiles, g_strdup (dl->request_uri), NULL);
        }
        g_hash_table_remove(priv->tile_queue, dl->uri);
        g_object_notify(G_OBJECT(map), "tiles-queued");
    } else if (!priv->is_disposed) {
        if ((soup_status == SOUP_STATUS_NOT_FOUND) || (soup_status == SOUP_STATUS_FORBIDDEN)) {
            /* Do not permanently poison missing_tiles when refreshing an existing cached tile */
            if (!dl->is_refresh)
                g_hash_table_insert(priv->missing_tiles, g_strdup(dl->request_uri), NULL);
            g_hash_table_remove(priv->tile_queue, dl->uri);
            g_object_notify(G_OBJECT(map), "tiles-queued");
        } else if (g_error_matches (error, G_IO_ERROR, G_IO_ERROR_CANCELLED)) {
            /* called as application exit, after osm_gps_map_download_cancel_all,
             * or by the viewport cancel pass */
            OsmTileQueueEntry *entry = g_hash_table_lookup (priv->tile_queue, dl->uri);
            gboolean stale_cancelled = entry && entry->stale_cancelled;
            gboolean requeue = entry && entry->requeue;
            int requeue_zoom = entry ? entry->zoom : 0;
            int requeue_x = entry ? entry->x : 0;
            int requeue_y = entry ? entry->y : 0;
            gboolean requeue_redraw = entry && entry->redraw;
            gboolean requeue_explicit = entry && entry->explicit;

            if (dl->filename)
                g_hash_table_remove (priv->refresh_attempts, dl->filename);

            g_hash_table_remove(priv->tile_queue, dl->uri);

            /* an explicit download_maps() request arrived after the viewport
             * cancelled this download: start it again */
            if (requeue)
                osm_gps_map_download_tile_full (map, requeue_zoom, requeue_x,
                                                requeue_y, requeue_redraw,
                                                requeue_explicit, dl->is_refresh);

            g_object_notify(G_OBJECT(map), "tiles-queued");

            /* The viewport cancelled this tile after it scrolled off screen.
             * If it is visible again, redraw so it gets queued again instead
             * of staying blank. */
            if (!priv->is_disposed && !requeue && stale_cancelled)
                osm_gps_map_map_redraw_idle (map);
        } else {
            g_warning("Error downloading tile: %d - %s", soup_status,
                      error ? error->message : soup_status_get_phrase(soup_status));

            g_hash_table_remove(priv->tile_queue, dl->uri);
            g_object_notify(G_OBJECT(map), "tiles-queued");
        }
    }

    if (body)
        g_bytes_unref (body);
    g_clear_error (&error);
    g_free(dl->request_uri);
    g_free(dl->folder);
    g_free(dl->filename);
    g_free(dl);
    /* Drop the download ref after this Soup callback returns. Unref from
     * here disposes the session on the callback stack. */
    g_idle_add (unref_in_idle, map);
}

static void
osm_gps_map_download_tile_full (OsmGpsMap *map, int zoom, int x, int y,
                                gboolean redraw, gboolean explicit,
                                gboolean is_refresh)
{
    SoupMessage *msg;
    OsmGpsMapPrivate *priv = map->priv;
    OsmTileDownload *dl = g_new0(OsmTileDownload,1);
    OsmTileQueueEntry *entry;

    //calculate the uri to download
    dl->uri = replace_map_uri(map, priv->repo_uri, zoom, x, y, FALSE);

    entry = g_hash_table_lookup (priv->tile_queue, dl->uri);

    //check the tile has not already been queued for download
    if (entry)
    {
        if (redraw) {
            /* the viewport now wants a tile queued by download_maps() */
            entry->redraw = TRUE;
            if (!entry->stale_cancelled &&
                g_cancellable_is_cancelled (entry->cancellable))
                entry->requeue = TRUE;
        }
        if (explicit) {
            /* An explicit download_maps() request must survive viewport
             * pans. */
            entry->explicit = TRUE;
            /* the viewport already cancelled it; retry when it finishes */
            if (g_cancellable_is_cancelled (entry->cancellable))
                entry->requeue = TRUE;
        }
        g_debug("Tile already downloading (or missing)");
        g_free(dl->uri);
        g_free(dl);
        return;
    }

    dl->request_uri = (priv->uri_format & URI_HAS_R)
        ? replace_map_uri (map, priv->repo_uri, zoom, x, y, TRUE)
        : g_strdup (dl->uri);

    if (g_hash_table_lookup_extended(priv->missing_tiles, dl->request_uri, NULL, NULL)) {
        g_debug("Tile already downloading (or missing)");
        g_free(dl->request_uri);
        g_free(dl->uri);
        g_free(dl);
        return;
    }

    dl->folder = g_strdup_printf("%s%c%d%c%d%c",
                        priv->cache_dir, G_DIR_SEPARATOR,
                        zoom, G_DIR_SEPARATOR,
                        x, G_DIR_SEPARATOR);
    dl->filename = g_strdup_printf("%s%d.%s",
                        dl->folder,
                        y,
                        priv->image_format);
    dl->map = map;
    dl->redraw = redraw;
    dl->is_refresh = is_refresh;

    g_debug("Download tile: %d,%d z:%d\n\t%s --> %s", x, y, zoom, dl->request_uri, dl->filename);

    msg = soup_message_new (SOUP_METHOD_GET, dl->request_uri);
    if (msg) {
        if (priv->is_google) {
            //Set maps.google.com as the referrer
            g_debug("Setting Google Referrer");
            soup_message_headers_append(soup_message_get_request_headers(msg), "Referer", "http://maps.google.com/");
            //For google satelite also set the appropriate cookie value
            if (priv->uri_format & URI_HAS_Q) {
                const char *cookie = g_getenv("GOOGLE_COOKIE");
                if (cookie) {
                    g_debug("Adding Google Cookie");
                    soup_message_headers_append(soup_message_get_request_headers(msg), "Cookie", cookie);
                }
            }
        }

        GCancellable *cancellable = g_cancellable_new ();
        entry = g_new0 (OsmTileQueueEntry, 1);
        entry->cancellable = cancellable;
        entry->zoom = zoom;
        entry->x = x;
        entry->y = y;
        entry->redraw = redraw;
        entry->explicit = explicit;
        g_hash_table_insert (priv->tile_queue, dl->uri, entry);
        dl->map = g_object_ref (map);
        /* libsoup does not take ownership of the message */
        soup_session_send_and_read_async(priv->soup_session, msg,
                                redraw ? G_PRIORITY_DEFAULT : G_PRIORITY_DEFAULT_IDLE,
                                cancellable,
                                (GAsyncReadyCallback)osm_gps_map_tile_download_complete,
                                dl);
        g_object_unref (msg);
        g_object_notify (G_OBJECT (map), "tiles-queued");
    } else {
        g_warning("Could not create soup message");
        g_free(dl->request_uri);
        g_free(dl->uri);
        g_free(dl->folder);
        g_free(dl->filename);
        g_free(dl);
    }
}

static void
osm_gps_map_download_tile (OsmGpsMap *map, int zoom, int x, int y, gboolean redraw)
{
    osm_gps_map_download_tile_full (map, zoom, x, y, redraw, !redraw, FALSE);
}

static GdkPixbuf *
osm_gps_map_load_cached_tile (OsmGpsMap *map, int zoom, int x, int y, gboolean *is_stale)
{
    OsmGpsMapPrivate *priv = map->priv;
    gchar *filename;
    const char *path;
    GdkPixbuf *pixbuf = NULL;
    OsmCachedTile *tile;
    gboolean has_disk_cache = (priv->cache_dir != NULL && priv->cache_dir[0] != '\0');

    if (is_stale)
        *is_stale = FALSE;

    filename = osm_gps_map_tile_filename (priv, zoom, x, y);
    path = filename;

    tile = g_hash_table_lookup (priv->tile_cache, filename);
    if (!tile && has_disk_cache)
    {
        pixbuf = gdk_pixbuf_new_from_file (filename, NULL);
        if (pixbuf)
        {
            if (osm_gps_map_tile_pixbuf_is_valid (pixbuf)) {
                tile = g_new0 (OsmCachedTile, 1);
                tile->pixbuf = pixbuf;
                g_hash_table_insert (priv->tile_cache, filename, tile);
                filename = NULL;
            } else {
                g_warning ("Error: Cached tile has invalid size %dx%d (expected %dx%d)",
                           gdk_pixbuf_get_width (pixbuf),
                           gdk_pixbuf_get_height (pixbuf),
                           TILESIZE, TILESIZE);
                g_clear_object (&pixbuf);
            }
        }
    }

    /* set/update the redraw_cycle timestamp on the tile */
    if (tile)
    {
        tile->redraw_cycle = priv->redraw_cycle;
        if (is_stale && priv->map_auto_download_enabled && has_disk_cache) {
            guint expiry = osm_gps_map_effective_tile_cache_expiry (map);
            if (expiry > 0 && tile->expiry_check_cycle != priv->redraw_cycle) {
                gint64 now_sec = g_get_real_time () / G_USEC_PER_SEC;
                tile->expiry_check_cycle = priv->redraw_cycle;
                if (!osm_gps_map_refresh_is_throttled (priv, path, expiry, now_sec) &&
                    osm_gps_map_tile_file_is_stale (path, expiry, now_sec)) {
                    *is_stale = TRUE;
                    osm_gps_map_record_refresh_attempt (priv, path, expiry, now_sec);
                }
            }
        }
        pixbuf = g_object_ref (tile->pixbuf);
    }

    g_free (filename);
    return pixbuf;
}

static GdkPixbuf *
osm_gps_map_find_bigger_tile (OsmGpsMap *map, int zoom, int x, int y,
                              int *zoom_found)
{
    GdkPixbuf *pixbuf;
    int next_zoom, next_x, next_y;

    if (zoom == 0) return NULL;
    next_zoom = zoom - 1;
    next_x = x / 2;
    next_y = y / 2;
    pixbuf = osm_gps_map_load_cached_tile (map, next_zoom, next_x, next_y, NULL);
    if (pixbuf)
        *zoom_found = next_zoom;
    else
        pixbuf = osm_gps_map_find_bigger_tile (map, next_zoom, next_x, next_y,
                                               zoom_found);
    return pixbuf;
}

static GdkPixbuf *
osm_gps_map_render_missing_tile_upscaled (OsmGpsMap *map, int zoom,
                                          int x, int y)
{
    GdkPixbuf *pixbuf, *big;
    int zoom_big;

    big = osm_gps_map_find_bigger_tile (map, zoom, x, y, &zoom_big);
    if (!big) return NULL;

    g_debug ("Found bigger tile (zoom = %d, wanted = %d)", zoom_big, zoom);

    pixbuf = osm_gps_map_render_tile_upscaled (map, big, zoom_big,
                                               zoom, x, y);
    g_object_unref (big);

    return pixbuf;
}
static GdkPixbuf*
osm_gps_map_render_tile_upscaled (OsmGpsMap *map, GdkPixbuf *big, int zoom_big,
                                  int zoom, int x, int y)
{
    GdkPixbuf *pixbuf, *area;
    int area_size, area_x, area_y;
    int modulo;
    int zoom_diff;

    /* get a Pixbuf for the area to magnify */
    if (!big)
        return NULL;

    zoom_diff = zoom - zoom_big;

    g_debug ("Upscaling by %d levels into tile %d,%d", zoom_diff, x, y);

    if (zoom_diff <= 0)
        return g_object_ref (big);

    if (zoom_diff <= 8) {
        area_size = TILESIZE >> zoom_diff;
        modulo = 1 << zoom_diff;
        area_x = wrap_mod (x, modulo) * area_size;
        area_y = wrap_mod (y, modulo) * area_size;
    } else {
        int shift = zoom_diff - 8;
        area_size = 1;
        area_x = wrap_mod (floor_div_pow2 (x, shift), TILESIZE);
        area_y = wrap_mod (floor_div_pow2 (y, shift), TILESIZE);
    }
    if (area_x < 0 || area_y < 0 || area_size <= 0 ||
        area_x > gdk_pixbuf_get_width (big) - area_size ||
        area_y > gdk_pixbuf_get_height (big) - area_size)
        return NULL;
    area = gdk_pixbuf_new_subpixbuf (big, area_x, area_y,
                                     area_size, area_size);
    if (!area)
        return NULL;
    pixbuf = gdk_pixbuf_scale_simple (area, TILESIZE, TILESIZE,
                                      GDK_INTERP_NEAREST);
    g_object_unref (area);
    return pixbuf;
}

static GdkPixbuf *
osm_gps_map_render_missing_tile (OsmGpsMap *map, int zoom, int x, int y)
{
    /* maybe TODO: render from downscaled tiles, if the following fails */
    return osm_gps_map_render_missing_tile_upscaled (map, zoom, x, y);
}

static inline int
osm_gps_map_effective_zoom_offset (OsmGpsMapPrivate *priv, int zoom)
{
    return (zoom > MIN_ZOOM) ? CLAMP (priv->tile_zoom_offset, 0, zoom - MIN_ZOOM) : 0;
}

static void
osm_gps_map_cancel_stale_tiles (OsmGpsMap *map, int tile_x0, int tile_y0,
                                int tiles_nx, int tiles_ny)
{
    OsmGpsMapPrivate *priv = map->priv;
    GHashTableIter iter;
    gpointer value;
    int zoom = priv->map_zoom;
    int zoom_offset = osm_gps_map_effective_zoom_offset (priv, zoom);
    int actual_zoom = zoom - zoom_offset;
    int actual_n = 1 << actual_zoom;
    int x0 = 0, x1 = -1, x0_mod = 0, x1_mod = -1;
    int y0 = 0, y1 = -1;
    gint64 x_span = 0;
    gboolean has_visible = (tiles_nx > 0 && tiles_ny > 0);

    if (has_visible) {
        /* Same virtual-to-tile mapping as osm_gps_map_load_tile, with X wrapped
         * modulo actual_n and Y kept linear. */
        x0 = floor_div_pow2 (tile_x0, zoom_offset);
        x1 = floor_div_pow2 (tile_x0 + tiles_nx - 1, zoom_offset);
        y0 = floor_div_pow2 (tile_y0, zoom_offset);
        y1 = floor_div_pow2 (tile_y0 + tiles_ny - 1, zoom_offset);
        x_span = (gint64)x1 - (gint64)x0 + 1;
        x0_mod = wrap_mod (x0, actual_n);
        x1_mod = wrap_mod (x1, actual_n);
    }

    g_hash_table_iter_init (&iter, priv->tile_queue);
    while (g_hash_table_iter_next (&iter, NULL, &value)) {
        OsmTileQueueEntry *entry = value;
        gboolean x_visible = FALSE;

        /* download_maps() jobs are explicit and must not be cancelled */
        if (entry->explicit)
            continue;

        if (has_visible) {
            if (x_span >= actual_n)
                x_visible = (entry->x >= 0 && entry->x < actual_n);
            else if (x0_mod <= x1_mod)
                x_visible = (entry->x >= x0_mod && entry->x <= x1_mod);
            else
                x_visible = (entry->x >= x0_mod && entry->x < actual_n) ||
                            (entry->x >= 0 && entry->x <= x1_mod);
        }

        if (!has_visible ||
            entry->zoom != actual_zoom ||
            !x_visible ||
            entry->y < y0 || entry->y > y1) {
            entry->stale_cancelled = TRUE;
            entry->requeue = FALSE;
            g_cancellable_cancel (entry->cancellable);
        }
    }
}

static void
osm_gps_map_load_tile (OsmGpsMap *map, cairo_t *cr, int zoom, int x, int y, int offset_x, int offset_y)
{
    OsmGpsMapPrivate *priv = map->priv;
    GdkPixbuf *pixbuf;
    gboolean stale = FALSE;
    int zoom_offset = osm_gps_map_effective_zoom_offset (priv, zoom);
    int target_x, target_y;

    g_debug("Load virtual tile %d,%d (%d,%d) z:%d", x, y, offset_x, offset_y, zoom);

    target_x = x;
    target_y = y;

    if (zoom > MIN_ZOOM) {
      zoom -= zoom_offset;
      x >>= zoom_offset;
      y >>= zoom_offset;
    }

    g_debug("Load actual tile %d,%d (%d,%d) z:%d", x, y, offset_x, offset_y, zoom);

    if (priv->repo_uri == NULL || g_strcmp0(priv->repo_uri, "none://") == 0) {
        osm_gps_map_blit_tile(map, priv->null_tile, cr, offset_x, offset_y,
                              priv->map_zoom, target_x, target_y);
        return;
    }

    /* try to get file from internal cache first */
    pixbuf = osm_gps_map_load_cached_tile(map, zoom, x, y, &stale);

    if(pixbuf) {
        g_debug("Found tile z:%d %d,%d", zoom, x, y);
        osm_gps_map_blit_tile(map, pixbuf, cr, offset_x, offset_y,
                              zoom, target_x, target_y);
        g_object_unref (pixbuf);
        if (stale && priv->map_auto_download_enabled) {
            osm_gps_map_download_tile_full(map, zoom, x, y, TRUE, FALSE, TRUE);
            if (priv->is_disposed)
                return;
        }
    } else {
        if (priv->map_auto_download_enabled) {
            osm_gps_map_download_tile(map, zoom, x, y, TRUE);
            if (priv->is_disposed)
                return;
        }

        /* try to render the tile by scaling cached tiles from other zoom
         * levels */
        pixbuf = osm_gps_map_render_missing_tile (map, zoom, x, y);
        if (pixbuf) {
            osm_gps_map_blit_tile(map, pixbuf, cr, offset_x, offset_y,
                                   zoom, target_x, target_y);
            g_object_unref (pixbuf);
        } else {
            /* prevent some artifacts when drawing not yet loaded areas. */
            g_warning ("Error getting missing tile"); /* FIXME: is this a warning? */
            draw_white_rectangle (cr, offset_x, offset_y, TILESIZE, TILESIZE);
        }
    }
}

static void
osm_gps_map_fill_tiles_pixel (OsmGpsMap *map, cairo_t *cr)
{
    OsmGpsMapPrivate *priv = map->priv;
    GtkAllocation allocation;
    int i,j, tile_x0, tile_y0, tiles_nx, tiles_ny;
    int offset_xn = 0;
    int offset_yn = 0;
    int offset_x;
    int offset_y;

    g_debug("Fill tiles: %d,%d z:%d", priv->map_x, priv->map_y, priv->map_zoom);

    gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);

    /* C / truncates toward 0; tile index must floor so negative map_x/map_y
     * stay aligned with overlays. Integer math keeps zoom 17-19 exact. */
    tile_x0 = priv->map_x / TILESIZE;
    tile_y0 = priv->map_y / TILESIZE;
    if (priv->map_x < 0 && (priv->map_x % TILESIZE) != 0)
        tile_x0--;
    if (priv->map_y < 0 && (priv->map_y % TILESIZE) != 0)
        tile_y0--;

    offset_x = tile_x0 * TILESIZE - priv->map_x;
    offset_y = tile_y0 * TILESIZE - priv->map_y;

    offset_xn = offset_x + EXTRA_BORDER;
    offset_yn = offset_y + EXTRA_BORDER;

    tiles_nx = (allocation.width  - offset_x) / TILESIZE + 1;
    tiles_ny = (allocation.height - offset_y) / TILESIZE + 1;

    int n = 1 << priv->map_zoom;
    for (i=tile_x0; i<(tile_x0+tiles_nx);i++)
    {
        int ix = wrap_mod (i, n);
        for (j=tile_y0;  j<(tile_y0+tiles_ny); j++)
        {
            if (j < 0 || j >= n)
            {
                /* draw white in areas outside map north/south poles */
                draw_white_rectangle (cr, offset_xn, offset_yn, TILESIZE, TILESIZE);
            }
            else
            {
                osm_gps_map_load_tile(map,
                                      cr,
                                      priv->map_zoom,
                                      ix,j,
                                      offset_xn - EXTRA_BORDER,offset_yn - EXTRA_BORDER);
                if (priv->is_disposed)
                    return;
            }
            offset_yn += TILESIZE;
        }
        offset_xn += TILESIZE;
        offset_yn = offset_y + EXTRA_BORDER;
    }

    osm_gps_map_cancel_stale_tiles(map, tile_x0, tile_y0, tiles_nx, tiles_ny);
}

static void
osm_gps_map_print_track (OsmGpsMap *map, OsmGpsMapTrack *track, cairo_t *cr)
{
    OsmGpsMapPrivate *priv = map->priv;

    GSList *pt,*points;
    OsmGpsMapPoint *highlight_point;
    GtkAllocation allocation;
    int x,y;
    gfloat lw, alpha;
    int map_y0;
    gint64 map_x0, center_x, world_px, seam_left, seam_right;
    gint64 last_x = 0;
    int last_y = 0;
    float last_lon = 0.0f;
    double pad, view_w, view_h;
    GdkRGBA color, highlight_color;

    g_object_get (track,
                  "track", &points,
                  "line-width", &lw,
                  "alpha", &alpha,
                  NULL);
    highlight_point = osm_gps_map_track_get_highlight_point(track);
    osm_gps_map_track_get_color(track, &color);
    osm_gps_map_track_get_highlight_color(track, &highlight_color);

    if (points == NULL)
        return;

    gboolean path_editable = FALSE;
    gboolean path_clickable = FALSE;
    g_object_get(track, "editable", &path_editable, NULL);
    g_object_get(track, "clickable", &path_clickable, NULL);

    cairo_set_line_width (cr, lw);
    cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
    cairo_set_line_cap (cr, CAIRO_LINE_CAP_ROUND);
    cairo_set_line_join (cr, CAIRO_LINE_JOIN_ROUND);

    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    world_px = world_width_px (priv->map_zoom);
    map_x0 = (gint64)priv->map_x - EXTRA_BORDER;
    map_y0 = priv->map_y - EXTRA_BORDER;
    center_x = (gint64)allocation.width / 2 + EXTRA_BORDER;
    seam_left = center_x - world_px / 2;
    seam_right = center_x + world_px / 2;
    pad = lw + DOT_RADIUS + 2.0;
    view_w = allocation.width + EXTRA_BORDER * 2;
    view_h = allocation.height + EXTRA_BORDER * 2;
    float max_rlat, min_rlat;
    viewport_rlat_bounds (priv->map_zoom, world_px,
                          (gint64)map_y0 - (gint64)ceil (pad) - 256,
                          (gint64)map_y0 + (gint64)ceil (view_h + pad) + 256,
                          &min_rlat, &max_rlat);
    int last_yzone = 0;
    OsmGpsMapPoint *prev_tp = NULL;

    for(pt = points; pt != NULL; pt = pt->next)
    {
        OsmGpsMapPoint *tp = pt->data;
        int yzone = (tp->rlat > max_rlat) ? 1 : (tp->rlat < min_rlat) ? -1 : 0;
        if (yzone != 0 && (pt == points || yzone == last_yzone)) {
            prev_tp = tp;
            last_yzone = yzone;
            continue;
        }
        if (prev_tp != NULL) {
            last_x = osm_gps_map_lon_to_screen_x (map, prev_tp->rlon, map_x0, center_x, world_px);
            last_y = lat2pixel (priv->map_zoom, prev_tp->rlat) - map_y0;
            last_lon = prev_tp->rlon;
            prev_tp = NULL;
        }

        gint64 sx = osm_gps_map_lon_to_screen_x (map, tp->rlon, map_x0, center_x, world_px);

        x = (int)sx;
        y = lat2pixel(priv->map_zoom, tp->rlat) - map_y0;

        /* first time through loop */
        if (pt == points)
        {
            if (x >= -pad && x <= view_w + pad && y >= -pad && y <= view_h + pad) {
                cairo_move_to(cr, x, y);
                cairo_line_to(cr, x, y);
                cairo_stroke(cr);
            }
        }
        else if (llabs (sx - last_x) > world_px / 2)
        {
            /* Segment crosses the anti-center seam: split at seam_left / seam_right. */
            gint64 seam_a = (last_x > sx) ? seam_right : seam_left;
            gint64 seam_b = (last_x > sx) ? seam_left : seam_right;
            gint64 dx = (last_x > sx) ? ((sx + world_px) - last_x) : ((sx - world_px) - last_x);
            int interm_y = (dx == 0) ? (last_y + y) / 2
                : (int)(last_y + (double)(y - last_y) / (double)dx * (double)(seam_a - last_x));
            cairo_move_to(cr, (double)last_x, last_y);
            cairo_line_to(cr, (double)seam_a, interm_y);
            cairo_stroke(cr);
            cairo_move_to(cr, (double)seam_b, interm_y);
            cairo_line_to(cr, x, y);
            cairo_stroke(cr);
        }
        else if (!((last_x < -pad && x < -pad) || (last_x > view_w + pad && x > view_w + pad) ||
                   (last_y < -pad && y < -pad) || (last_y > view_h + pad && y > view_h + pad)))
        {
            cairo_move_to(cr, (double)last_x, last_y);
            cairo_line_to(cr, x, y);
            cairo_stroke(cr);
        }

        if(path_editable || path_clickable || tp == highlight_point)
        {
            if (x >= -pad && x <= view_w + pad && y >= -pad && y <= view_h + pad) {
                if(tp == highlight_point)
                {
                    cairo_set_source_rgba (cr, highlight_color.red, highlight_color.green, highlight_color.blue, highlight_color.alpha);
                    cairo_arc (cr, x, y, DOT_RADIUS, 0.0, 2 * M_PI);
                    cairo_stroke(cr);
                    cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
                }
                else
                {
                    cairo_arc (cr, x, y, DOT_RADIUS, 0.0, 2 * M_PI);
                    cairo_stroke(cr);
                }
            }

            /* This draws the breaker point, do this only when the track is editable. */
            if(pt != points && path_editable)
            {
                double mid_y = (last_y + y) / 2.0;
                if (mid_y >= -pad && mid_y <= view_h + pad) {
                    gint64 mid_x;
                    if (fabs((double)tp->rlon - (double)last_lon) > (double)(float)M_PI) {
                        float midpoint_lon = (tp->rlon + last_lon) / 2.0f;
                        midpoint_lon += (midpoint_lon > 0 ||
                                         (midpoint_lon == 0 && priv->center_rlon < 0)) ? -M_PI : M_PI;
                        mid_x = osm_gps_map_lon_to_screen_x (map, midpoint_lon, map_x0, center_x, world_px);
                    } else {
                        gint64 mid_unwrapped = last_x + wrap_dx_i64 (sx - last_x, world_px) / 2;
                        mid_x = center_x + wrap_dx_i64 (mid_unwrapped - center_x, world_px);
                    }
                    if (mid_x >= -pad && mid_x <= view_w + pad) {
                        cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha*0.75);
                        cairo_arc(cr, (double)mid_x, mid_y, DOT_RADIUS, 0.0, 2*M_PI);
                        cairo_stroke(cr);
                        cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
                    }
                }
            }
        }

        last_x = sx;
        last_y = y;
        last_lon = tp->rlon;
        last_yzone = yzone;
    }
}

/* Prints the gps trip history, and any other tracks */
static void
osm_gps_map_print_tracks (OsmGpsMap *map, cairo_t *cr)
{
    GList *tmp;
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->trip_history_show_enabled) {
        osm_gps_map_print_track (map, priv->gps_track, cr);
    }

    for (tmp = priv->tracks.head; tmp != NULL; tmp = tmp->next)
        osm_gps_map_print_track (map, OSM_GPS_MAP_TRACK(tmp->data), cr);
}

static void
polygon_build_path (OsmGpsMapPrivate *priv, cairo_t *cr, GSList *points,
                    gint64 map_x0_64, int map_y0, gint64 world_px, gint64 shift_x,
                    gint64 *first_x_out, int *first_y_out)
{
    gint64 prev_px = 0, first_x = 0;
    int first_y = 0;
    for (GSList *pt = points; pt != NULL; pt = pt->next) {
        OsmGpsMapPoint *tp = pt->data;
        gint64 px = (gint64)lon2pixel (priv->map_zoom, tp->rlon);
        px = (pt == points) ? px : (prev_px + wrap_dx_i64 (px - prev_px, world_px));
        prev_px = px;
        int x = (int)(px - map_x0_64 + shift_x);
        int y = lat2pixel (priv->map_zoom, tp->rlat) - map_y0;
        if (pt == points) {
            cairo_move_to (cr, x, y);
            first_x = x;
            first_y = y;
        }
        cairo_line_to (cr, x, y);
    }
    cairo_line_to (cr, first_x, first_y);
    if (first_x_out) *first_x_out = first_x;
    if (first_y_out) *first_y_out = first_y;
}

static void
osm_gps_map_print_polygon (OsmGpsMap *map, OsmGpsMapPolygon *poly, cairo_t *cr)
{
    OsmGpsMapPrivate *priv = map->priv;

    GSList *pt,*points;
    OsmGpsMapPoint *highlight_point = NULL;
    int y;
    gfloat lw, alpha;
    int map_y0;
    GdkRGBA color, highlight_color;
    gfloat shade_alpha;

    OsmGpsMapTrack* track = osm_gps_map_polygon_get_track(poly);

    if(!track)
        return;
    g_object_get (track,
                  "track", &points,
                  "line-width", &lw,
                  "alpha", &alpha,
                  NULL);
    highlight_point = osm_gps_map_track_get_highlight_point(track);
    osm_gps_map_track_get_color(track, &color);
    osm_gps_map_track_get_highlight_color(track, &highlight_color);

    if (points == NULL)
        return;

    gboolean path_editable = FALSE;
    gboolean path_clickable = FALSE;
    gboolean poly_shaded = FALSE;
    gboolean breakable = TRUE;
    g_object_get(poly, "editable", &path_editable, NULL);
    g_object_get(poly, "clickable", &path_clickable, NULL);
    g_object_get(poly, "shaded", &poly_shaded, NULL);
    g_object_get(poly, "shade_alpha", &shade_alpha, NULL);
    g_object_get(poly, "breakable", &breakable, NULL);

    cairo_set_line_width (cr, lw);
    cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
    cairo_set_line_cap (cr, CAIRO_LINE_CAP_ROUND);
    cairo_set_line_join (cr, CAIRO_LINE_JOIN_ROUND);

    GtkAllocation allocation;
    gint64 world_px = world_width_px (priv->map_zoom);
    gint64 map_x0_64 = (gint64)priv->map_x - EXTRA_BORDER;
    gint64 center_x, shift_x;
    gint64 prev_px = 0, first_x = 0, last_x = 0;
    int first_y = 0, last_y = 0;
    gboolean draw_dots = (path_editable || path_clickable || highlight_point != NULL);

    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    map_y0 = priv->map_y - EXTRA_BORDER;
    center_x = (gint64)allocation.width / 2 + EXTRA_BORDER;
    shift_x = osm_gps_map_polygon_shift_x (map, points, map_x0_64, center_x, world_px);

    polygon_build_path (priv, cr, points, map_x0_64, map_y0, world_px, shift_x, &first_x, &first_y);
    if (poly_shaded && !draw_dots) {
        cairo_stroke_preserve (cr);
        cairo_set_source_rgba (cr, color.red, color.green, color.blue, shade_alpha);
        cairo_fill (cr);
        return;
    }
    cairo_stroke (cr);

    if (draw_dots)
    {
        for(pt = points; pt != NULL; pt = pt->next)
        {
            OsmGpsMapPoint *tp = pt->data;
            gint64 px = (gint64)lon2pixel(priv->map_zoom, tp->rlon);
            px = (pt == points) ? px : (prev_px + wrap_dx_i64 (px - prev_px, world_px));
            prev_px = px;
            gint64 vx = px - map_x0_64 + shift_x;
            y = lat2pixel(priv->map_zoom, tp->rlat) - map_y0;

            if (tp == highlight_point)
            {
                cairo_set_source_rgba (cr, highlight_color.red, highlight_color.green, highlight_color.blue, highlight_color.alpha);
                cairo_arc (cr, (double)vx, y, DOT_RADIUS, 0.0, 2 * M_PI);
                cairo_stroke(cr);
                cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
            }
            else if (path_editable || path_clickable)
            {
                cairo_arc (cr, (double)vx, y, DOT_RADIUS, 0.0, 2 * M_PI);
                cairo_stroke(cr);
            }

            /* This draws the breaker point, do this only when the polygon is editable and breakable. */
            if((pt != points) && path_editable && breakable)
            {
                cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha*0.75);
                cairo_arc(cr, (last_x + vx)/2.0, (last_y+y)/2.0, DOT_RADIUS, 0.0, 2*M_PI);
                cairo_stroke(cr);
                cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
            }
            last_x = vx; last_y = y;
        }

        if(path_editable && breakable)
        {
            cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha*0.75);
            cairo_arc(cr, (last_x + first_x)/2.0, (last_y+first_y)/2.0, DOT_RADIUS, 0.0, 2*M_PI);
            cairo_stroke(cr);
        }
        cairo_set_source_rgba (cr, color.red, color.green, color.blue, alpha);
    }

    if (poly_shaded)
    {
        cairo_set_source_rgba (cr, color.red, color.green, color.blue, shade_alpha);
        polygon_build_path (priv, cr, points, map_x0_64, map_y0, world_px, shift_x, NULL, NULL);
        cairo_fill (cr);
    }
}

static void
osm_gps_map_print_polygons (OsmGpsMap *map, cairo_t* cr)
{
    GList *tmp;
    OsmGpsMapPrivate *priv = map->priv;

    for (tmp = priv->polygons.head; tmp != NULL; tmp = tmp->next)
        osm_gps_map_print_polygon (map, OSM_GPS_MAP_POLYGON(tmp->data), cr);
}


static gboolean
osm_gps_map_purge_cache_check(gpointer key, gpointer value, gpointer user)
{
   return (((OsmCachedTile*)value)->redraw_cycle != ((OsmGpsMapPrivate*)user)->redraw_cycle);
}

static void
osm_gps_map_purge_cache (OsmGpsMap *map)
{
   OsmGpsMapPrivate *priv = map->priv;

   if (g_hash_table_size (priv->tile_cache) < priv->max_tile_cache_size)
       return;

   /* run through the cache, and remove the tiles which have not been used
    * during the last redraw operation */
   g_hash_table_foreach_remove(priv->tile_cache, osm_gps_map_purge_cache_check, priv);
}

static gboolean
osm_gps_map_layers_busy (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    GList *layers = layers_snapshot (priv);
    GList *list;
    guint add_gen = priv->layers_add_gen;
    gboolean busy = FALSE;
    gboolean mapped = gtk_widget_get_mapped (GTK_WIDGET (map));

    for (list = layers; list != NULL; list = list->next) {
        gboolean now_mapped;

        if (!queue_index_contains (&priv->layer_links, list->data))
            continue;
        busy = osm_gps_map_layer_busy (list->data);
        if (priv->is_disposed)
            break;
        now_mapped = gtk_widget_get_mapped (GTK_WIDGET (map));
        if (mapped && !now_mapped)
            break;
        mapped = now_mapped;
        if (busy && queue_index_contains (&priv->layer_links, list->data))
            break;
        busy = FALSE;
        if (priv->layers_add_gen != add_gen) {
            add_gen = priv->layers_add_gen;
            if (layers_has_added (&priv->layers, layers)) {
                busy = TRUE;
                break;
            }
        }
    }

    g_list_free_full (layers, g_object_unref);
    return busy;
}

static gboolean
osm_gps_map_drag_exposes_tiles (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    GtkAllocation allocation;
    int tile_span;
    int tile_x0, tile_y0;
    int hidden_left, hidden_top;
    int hidden_right, hidden_bottom;

    if (priv->drag_mouse_dx == 0 && priv->drag_mouse_dy == 0)
        return FALSE;

    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    tile_span = TILESIZE << osm_gps_map_effective_zoom_offset (priv, priv->map_zoom);

    tile_x0 = priv->map_x / tile_span;
    tile_y0 = priv->map_y / tile_span;
    if (priv->map_x < 0 && (priv->map_x % tile_span) != 0)
        tile_x0--;
    if (priv->map_y < 0 && (priv->map_y % tile_span) != 0)
        tile_y0--;

    hidden_left = priv->map_x - tile_x0 * tile_span;
    hidden_top = priv->map_y - tile_y0 * tile_span;
    hidden_right = (tile_span -
        ((allocation.width % tile_span) + hidden_left) % tile_span) % tile_span;
    hidden_bottom = (tile_span -
        ((allocation.height % tile_span) + hidden_top) % tile_span) % tile_span;

    if (priv->drag_mouse_dx > 0 && priv->drag_mouse_dx > hidden_left)
        return TRUE;
    if (priv->drag_mouse_dx < 0 && priv->drag_mouse_dx < -hidden_right)
        return TRUE;
    if (priv->drag_mouse_dy > 0 && priv->drag_mouse_dy > hidden_top)
        return TRUE;
    if (priv->drag_mouse_dy < 0 && priv->drag_mouse_dy < -hidden_bottom)
        return TRUE;

    return FALSE;
}

gboolean
osm_gps_map_map_redraw (OsmGpsMap *map)
{
    cairo_t *cr;
    int w, h;
    OsmGpsMapPrivate *priv = map->priv;
    GtkWidget *widget = GTK_WIDGET(map);
    gboolean mapped;
    gboolean now_mapped;

    /* dont't redraw if we have not been shown yet */
    if (priv->is_disposed || !priv->pixmap)
        return FALSE;

    mapped = gtk_widget_get_mapped (widget);
    g_object_ref (map);

    /* don't redraw the entire map while the OSD is doing */
    /* some animation or the like. This is to keep the animation */
    /* fluid */
    {
        gboolean busy = osm_gps_map_layers_busy (map);
        if (priv->is_disposed) {
            g_object_unref (map);
            return FALSE;
        }
        now_mapped = gtk_widget_get_mapped (widget);
        if (mapped && !now_mapped) {
            priv->redraw_pending = TRUE;
            g_object_unref (map);
            return FALSE;
        }
        mapped = now_mapped;
        if (busy) {
            if (mapped)
                osm_gps_map_map_redraw_idle (map);
            else
                priv->redraw_pending = TRUE;
            g_object_unref (map);
            return FALSE;
        }
    }
    priv->redraw_retry_delay = 0;

    if (priv->is_dragging && osm_gps_map_drag_exposes_tiles (map))
    {
        int dx = priv->drag_mouse_dx;
        int dy = priv->drag_mouse_dy;

        priv->map_x = osm_gps_map_bound_map_x (priv, (gint64)priv->map_x - dx);
        priv->map_y -= dy;
        priv->drag_start_map_x = priv->map_x;
        priv->drag_start_map_y = priv->map_y;
        priv->drag_start_mouse_x += dx;
        priv->drag_start_mouse_y += dy;
        priv->drag_mouse_dx = 0;
        priv->drag_mouse_dy = 0;

        if (dx || dy) {
            center_coord_update(map);
            if (priv->is_disposed) {
                g_object_unref (map);
                return FALSE;
            }
            now_mapped = gtk_widget_get_mapped (widget);
            if (mapped && !now_mapped) {
                priv->redraw_pending = TRUE;
                g_object_unref (map);
                return FALSE;
            }
            mapped = now_mapped;
        }
    }

    if (priv->idle_map_redraw != 0) {
        g_source_remove (priv->idle_map_redraw);
        priv->idle_map_redraw = 0;
    }
    priv->redraw_pending = FALSE;

    /* paint to the backing surface */
    cr = cairo_create (priv->pixmap);

    priv->redraw_cycle++;

    /* clear white background */
    w = gtk_widget_get_allocated_width (widget);
    h = gtk_widget_get_allocated_height (widget);
    draw_white_rectangle(cr, 0, 0, w + EXTRA_BORDER * 2, h + EXTRA_BORDER * 2);

    osm_gps_map_fill_tiles_pixel(map, cr);
    if (priv->is_disposed) {
        cairo_destroy (cr);
        g_object_unref (map);
        return FALSE;
    }
    now_mapped = gtk_widget_get_mapped (widget);
    if (mapped && !now_mapped) {
        priv->redraw_pending = TRUE;
        cairo_destroy (cr);
        g_object_unref (map);
        return FALSE;
    }
    mapped = now_mapped;

    osm_gps_map_print_tracks(map, cr);
    osm_gps_map_print_polygons(map, cr);
    osm_gps_map_print_images(map, cr);

    /* draw the gps point using the appropriate virtual private method */
    if (priv->gps_track_used && priv->gps_point_enabled) {
        OsmGpsMapClass *klass = OSM_GPS_MAP_GET_CLASS(map);
        if (klass->draw_gps_point)
            klass->draw_gps_point (map, cr);
        if (priv->is_disposed) {
            cairo_destroy (cr);
            g_object_unref (map);
            return FALSE;
        }
        now_mapped = gtk_widget_get_mapped (widget);
        if (mapped && !now_mapped) {
            priv->redraw_pending = TRUE;
            cairo_destroy (cr);
            g_object_unref (map);
            return FALSE;
        }
        mapped = now_mapped;
    }

    if (priv->layers.head) {
        GList *layers = layers_snapshot (priv);
        GList *list;
        guint add_gen = priv->layers_add_gen;
        gboolean hidden = FALSE;

        for (list = layers; list != NULL; list = list->next) {
            if (!queue_index_contains (&priv->layer_links, list->data))
                continue;
            osm_gps_map_layer_render (list->data, map);
            if (priv->is_disposed)
                break;
            now_mapped = gtk_widget_get_mapped (widget);
            if (mapped && !now_mapped) {
                hidden = TRUE;
                break;
            }
            mapped = now_mapped;
        }
        if (!priv->is_disposed && !hidden && priv->layers_add_gen != add_gen &&
            layers_has_added (&priv->layers, layers))
            osm_gps_map_map_redraw_idle (map);
        g_list_free_full (layers, g_object_unref);
        if (priv->is_disposed) {
            cairo_destroy (cr);
            g_object_unref (map);
            return FALSE;
        }
        if (hidden) {
            priv->redraw_pending = TRUE;
            cairo_destroy (cr);
            g_object_unref (map);
            return FALSE;
        }
    }

    osm_gps_map_purge_cache(map);
    gtk_widget_queue_draw (GTK_WIDGET (map));

    cairo_destroy (cr);
    g_object_unref (map);

    return FALSE;
}

static gboolean
osm_gps_map_map_redraw_idle_cb (gpointer data)
{
    OsmGpsMap *map = OSM_GPS_MAP (data);
    OsmGpsMapPrivate *priv = map->priv;
    gboolean ret;
    gboolean mapped;
    gboolean now_mapped;

    g_object_ref (map);

    priv->idle_map_redraw = 0;
    if (priv->is_disposed) {
        g_object_unref (map);
        return FALSE;
    }

    priv->redraw_pending = FALSE;
    mapped = gtk_widget_get_mapped (GTK_WIDGET (map));
    if (priv->pixmap) {
        gboolean busy = osm_gps_map_layers_busy (map);
        if (priv->is_disposed) {
            g_object_unref (map);
            return FALSE;
        }
        now_mapped = gtk_widget_get_mapped (GTK_WIDGET (map));
        if (mapped && !now_mapped) {
            priv->redraw_pending = TRUE;
            g_object_unref (map);
            return FALSE;
        }
        mapped = now_mapped;
        if (busy) {
            if (!mapped) {
                priv->redraw_pending = TRUE;
            } else if (priv->idle_map_redraw == 0) {
                priv->redraw_retry_delay = priv->redraw_retry_delay
                    ? MIN (priv->redraw_retry_delay * 2, 1000) : 50;
                priv->idle_map_redraw = g_timeout_add_full (G_PRIORITY_DEFAULT_IDLE,
                                                           priv->redraw_retry_delay,
                                                           osm_gps_map_map_redraw_idle_cb, map, NULL);
            }
            g_object_unref (map);
            return FALSE;
        }
    }
    ret = osm_gps_map_map_redraw (map);
    g_object_unref (map);
    return ret;
}

void
osm_gps_map_map_redraw_idle (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;

    if (!priv->is_disposed && priv->idle_map_redraw == 0)
        priv->idle_map_redraw = g_idle_add (osm_gps_map_map_redraw_idle_cb, map);
}

static void
osm_gps_map_widget_map (GtkWidget *widget)
{
    OsmGpsMap *map = OSM_GPS_MAP (widget);

    GTK_WIDGET_CLASS (osm_gps_map_parent_class)->map (widget);
    if (map->priv->redraw_pending)
        osm_gps_map_map_redraw_idle (map);
}

static void
osm_gps_map_widget_unmap (GtkWidget *widget)
{
    OsmGpsMapPrivate *priv = OSM_GPS_MAP (widget)->priv;
    gboolean had_drag = FALSE;

    if (priv->idle_map_redraw != 0) {
        g_source_remove (priv->idle_map_redraw);
        priv->idle_map_redraw = 0;
        priv->redraw_pending = TRUE;
    }
    if (priv->drag_expose_source != 0) {
        g_source_remove (priv->drag_expose_source);
        priv->drag_expose_source = 0;
    }
    had_drag = priv->is_button_down || priv->is_dragging ||
        priv->is_dragging_point || priv->is_clicked_point ||
        priv->drag_mouse_dx || priv->drag_mouse_dy ||
        priv->drag_counter >= 0;
    priv->is_button_down = FALSE;
    priv->is_dragging = FALSE;
    priv->is_dragging_point = FALSE;
    priv->is_clicked_point = FALSE;
    priv->clicked_point_editable = FALSE;
    priv->drag_point = NULL;
    priv->drag_track = NULL;
    priv->drag_counter = -1;
    priv->drag_mouse_dx = 0;
    priv->drag_mouse_dy = 0;
    if (had_drag)
        gtk_widget_queue_draw (widget);
    GTK_WIDGET_CLASS (osm_gps_map_parent_class)->unmap (widget);
}

/* call this to update center_rlat and center_rlon after
 * changin map_x or map_y */
static void
center_coord_update(OsmGpsMap *map) {

    GtkWidget *widget = GTK_WIDGET(map);
    OsmGpsMapPrivate *priv = map->priv;
    GtkAllocation allocation;

    gtk_widget_get_allocation(widget, &allocation);
    gint64 pixel_x = (gint64)priv->map_x + allocation.width/2;
    gint pixel_y = priv->map_y + allocation.height/2;

    priv->center_rlon = pixel2lon_wrapped(priv->map_zoom, pixel_x);
    priv->center_rlat = pixel2lat(priv->map_zoom, pixel_y);

    g_signal_emit_by_name(widget, "changed");
}

/* Automatically center the map if the current point, i.e the most recent
 * gps point, approaches the edge, and map_auto_center is set. Does not
 * request the map be redrawn */
static void
maybe_autocenter_map (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;
    GtkAllocation allocation;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;
    gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);

    if(priv->map_auto_center_enabled)   {
        int pixel_x = lon2pixel(priv->map_zoom, priv->gps->rlon);
        int pixel_y = lat2pixel(priv->map_zoom, priv->gps->rlat);
        int width = allocation.width;
        int height = allocation.height;
        gint64 world_px = world_width_px (priv->map_zoom);
        gint64 x = (gint64)(width / 2) +
                   wrap_dx_i64 ((gint64)pixel_x - priv->map_x - width / 2, world_px);
        int y = pixel_y - priv->map_y;
        if( x < (width/2 - width/8)     || x > (width/2 + width/8)  ||
            y < (height/2 - height/8)   || y > (height/2 + height/8)) {

            priv->map_x = pixel_x - allocation.width/2;
            priv->map_y = pixel_y - allocation.height/2;
            center_coord_update(map);
        }
    }
}

static gboolean
on_window_key_press(GtkWidget *widget, GdkEventKey *event, OsmGpsMapPrivate *priv)
{
    int i;
    int step;
    gboolean handled;
    GtkAllocation allocation;
    OsmGpsMap *map = OSM_GPS_MAP(widget);

    /* if no keybindings are set, let the app handle them... */
    if (!priv->keybindings_enabled)
        return FALSE;

    handled = FALSE;
    gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);
    step = allocation.width/OSM_GPS_MAP_SCROLL_STEP;

    /* the map handles some keys on its own */
    for (i = 0; i < OSM_GPS_MAP_KEY_MAX; i++) {
        /* not the key we have a binding for */
        if (map->priv->keybindings[i] != event->keyval)
            continue;

        switch(i) {
            case OSM_GPS_MAP_KEY_FULLSCREEN: {
                GtkWidget *toplevel = gtk_widget_get_toplevel(GTK_WIDGET(widget));
                if(!priv->is_fullscreen)
                    gtk_window_fullscreen(GTK_WINDOW(toplevel));
                else
                    gtk_window_unfullscreen(GTK_WINDOW(toplevel));

                priv->is_fullscreen = !priv->is_fullscreen;
                handled = TRUE;
                } break;
            case OSM_GPS_MAP_KEY_ZOOMIN:
                osm_gps_map_zoom_in(map);
                handled = TRUE;
                break;
            case OSM_GPS_MAP_KEY_ZOOMOUT:
                osm_gps_map_zoom_out(map);
                handled = TRUE;
                break;
            case OSM_GPS_MAP_KEY_UP:
                priv->map_y -= step;
                center_coord_update(map);
                osm_gps_map_map_redraw_idle(map);
                handled = TRUE;
                break;
            case OSM_GPS_MAP_KEY_DOWN:
                priv->map_y += step;
                center_coord_update(map);
                osm_gps_map_map_redraw_idle(map);
                handled = TRUE;
                break;
              case OSM_GPS_MAP_KEY_LEFT:
                priv->map_x = osm_gps_map_bound_map_x (priv, (gint64)priv->map_x - step);
                center_coord_update(map);
                osm_gps_map_map_redraw_idle(map);
                handled = TRUE;
                break;
            case OSM_GPS_MAP_KEY_RIGHT:
                priv->map_x = osm_gps_map_bound_map_x (priv, (gint64)priv->map_x + step);
                center_coord_update(map);
                osm_gps_map_map_redraw_idle(map);
                handled = TRUE;
                break;
            default:
                break;
        }
    }

    return handled;
}

static void
poly_track_count_add (OsmGpsMapPrivate *priv, OsmGpsMapTrack *track, int delta)
{
    if (!track || !priv->poly_track_counts || delta == 0)
        return;
    int c = (int)GPOINTER_TO_UINT (g_hash_table_lookup (priv->poly_track_counts, track)) + delta;
    if (c <= 0)
        g_hash_table_remove (priv->poly_track_counts, track);
    else
        g_hash_table_insert (priv->poly_track_counts, track, GUINT_TO_POINTER ((guint)c));
}

static gboolean
map_references_track (OsmGpsMapPrivate *priv, OsmGpsMapTrack *track)
{
    if (!track)
        return FALSE;
    return priv->gps_track == track ||
           queue_index_contains (&priv->track_links, track) ||
           (priv->poly_track_counts && g_hash_table_contains (priv->poly_track_counts, track));
}

static void
cancel_point_drag (OsmGpsMapPrivate *priv, OsmGpsMapTrack *track);

static void
on_track_finalized (gpointer data, GObject *where_the_object_was)
{
    OsmGpsMapPrivate *priv = OSM_GPS_MAP (data)->priv;
    cancel_point_drag (priv, (OsmGpsMapTrack *)where_the_object_was);
    if (priv->connected_tracks)
        g_hash_table_remove (priv->connected_tracks, where_the_object_was);
}

static void
disconnect_track_signals (OsmGpsMapTrack *track, OsmGpsMap *map);

static void
on_gps_point_added (OsmGpsMapTrack *track, OsmGpsMapPoint *point, OsmGpsMap *map)
{
    if (!map_references_track (map->priv, track)) {
        disconnect_track_signals (track, map);
        return;
    }
    osm_gps_map_map_redraw_idle (map);
    maybe_autocenter_map (map);
}

static void
on_track_changed (OsmGpsMapTrack *track, GParamSpec *pspec, OsmGpsMap *map)
{
    if (!map_references_track (map->priv, track)) {
        disconnect_track_signals (track, map);
        return;
    }
    g_object_ref (map);
    if (track == map->priv->gps_track &&
        pspec && g_strcmp0 (pspec->name, "line-width") == 0) {
        gfloat width = map->priv->gps_track_width;
        g_object_get (track, "line-width", &width, NULL);
        if (width != map->priv->gps_track_width) {
            map->priv->gps_track_width = width;
            if (!map->priv->is_disposed)
                g_object_notify (G_OBJECT (map), "gps-track-width");
        }
    }
    if (!map->priv->is_disposed)
        osm_gps_map_map_redraw_idle (map);
    g_object_unref (map);
}

static void
cancel_point_drag (OsmGpsMapPrivate *priv, OsmGpsMapTrack *track)
{
    if (!priv->is_dragging_point && !priv->is_clicked_point)
        return;
    if (track != NULL && priv->drag_track != track)
        return;
    priv->is_dragging_point = FALSE;
    priv->is_clicked_point = FALSE;
    priv->clicked_point_editable = FALSE;
    priv->drag_point = NULL;
    priv->drag_track = NULL;
    priv->is_button_down = FALSE;
}

static void
on_track_point_inserted (OsmGpsMapTrack *track, int pos, OsmGpsMap *map)
{
    if (!map_references_track (map->priv, track)) {
        disconnect_track_signals (track, map);
        return;
    }
    osm_gps_map_map_redraw_idle (map);
}

static void
on_track_point_removed (OsmGpsMapTrack *track, int pos, OsmGpsMap *map)
{
    cancel_point_drag (map->priv, track);
    if (!map_references_track (map->priv, track)) {
        disconnect_track_signals (track, map);
        return;
    }
    osm_gps_map_map_redraw_idle (map);
}

static void
track_disconnect_raw (gpointer track, OsmGpsMap *map)
{
    g_object_weak_unref (G_OBJECT (track), on_track_finalized, map);
    g_signal_handlers_disconnect_by_func (track, G_CALLBACK (on_gps_point_added), map);
    g_signal_handlers_disconnect_by_func (track, G_CALLBACK (on_track_changed), map);
    g_signal_handlers_disconnect_by_func (track, G_CALLBACK (on_track_point_inserted), map);
    g_signal_handlers_disconnect_by_func (track, G_CALLBACK (on_track_point_removed), map);
}

static void
disconnect_track_signals (OsmGpsMapTrack *track, OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    if (track && priv->connected_tracks && g_hash_table_remove (priv->connected_tracks, track))
        track_disconnect_raw (track, map);
}

static void
connect_track_signals (OsmGpsMapTrack *track, OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    if (!track || !priv->connected_tracks || !g_hash_table_add (priv->connected_tracks, track))
        return;
    g_object_weak_ref (G_OBJECT (track), on_track_finalized, map);
    g_signal_connect (track, "point-added", G_CALLBACK (on_gps_point_added), map);
    g_signal_connect (track, "notify", G_CALLBACK (on_track_changed), map);
    g_signal_connect (track, "point-inserted", G_CALLBACK (on_track_point_inserted), map);
    g_signal_connect (track, "point-removed", G_CALLBACK (on_track_point_removed), map);
}

G_GNUC_INTERNAL void
_osm_gps_map_polygon_track_changed (OsmGpsMap *map, OsmGpsMapPolygon *poly,
                                    OsmGpsMapTrack *old_track, OsmGpsMapTrack *new_track)
{
    OsmGpsMapPrivate *priv = map->priv;
    int copies = queue_index_count (&priv->poly_links, poly);
    if (copies <= 0)
        return;
    poly_track_count_add (priv, old_track, -copies);
    poly_track_count_add (priv, new_track, copies);
    connect_track_signals (new_track, map);
    if (old_track && !map_references_track (priv, old_track)) {
        cancel_point_drag (priv, old_track);
        disconnect_track_signals (old_track, map);
    }
}

static void
on_polygon_changed (OsmGpsMapPolygon *poly, GParamSpec *pspec, OsmGpsMap *map)
{
    if (pspec && g_strcmp0 (pspec->name, "track") == 0) {
        cancel_point_drag (map->priv, NULL);
        connect_track_signals (osm_gps_map_polygon_get_track (poly), map);
    }
    osm_gps_map_map_redraw_idle (map);
}

static void
osm_gps_map_init (OsmGpsMap *object)
{
    int i;
    OsmGpsMapPrivate *priv;

    priv = osm_gps_map_get_instance_private (object);
    object->priv = priv;

    priv->pixmap = NULL;

    priv->gps = osm_gps_map_point_new_radians(0.0, 0.0);
    priv->gps_track_width = 4.0f;
    priv->gps_track_used = FALSE;
    priv->gps_heading = OSM_GPS_MAP_INVALID;

    g_queue_init (&priv->tracks);
    g_queue_init (&priv->polygons);
    g_queue_init (&priv->images);
    g_queue_init (&priv->layers);
    queue_index_init (&priv->image_links);
    queue_index_init (&priv->track_links);
    queue_index_init (&priv->poly_links);
    priv->poly_track_counts = g_hash_table_new (NULL, NULL);
    priv->connected_tracks = g_hash_table_new (NULL, NULL);
    queue_index_init (&priv->layer_links);
    priv->images_dirty = FALSE;

    priv->gps_track = osm_gps_map_track_new();
    connect_track_signals (priv->gps_track, object);

    priv->drag_counter = 0;
    priv->drag_mouse_dx = 0;
    priv->drag_mouse_dy = 0;
    priv->drag_start_mouse_x = 0;
    priv->drag_start_mouse_y = 0;

    priv->uri_format = 0;
    priv->is_google = FALSE;

    priv->map_source = 0;

    priv->keybindings_enabled = FALSE;
    for (i = 0; i < OSM_GPS_MAP_KEY_MAX; i++)
        priv->keybindings[i] = 0;


    /* set the user agent */
    priv->soup_session = soup_session_new ();
    soup_session_set_user_agent (priv->soup_session, USER_AGENT);

    /* hash table maps tile download URIs to queue entries and owns both */
    priv->tile_queue = g_hash_table_new_full (g_str_hash, g_str_equal,
                                              g_free, (GDestroyNotify)tile_queue_entry_free);

    //Some mapping providers (Google) have varying degrees of tiles at multiple
    //zoom levels
    priv->missing_tiles = g_hash_table_new_full (g_str_hash, g_str_equal,
                                                 g_free, NULL);

    /* memory cache for most recently used tiles */
    priv->tile_cache = g_hash_table_new_full (g_str_hash, g_str_equal,
                                              g_free, (GDestroyNotify)cached_tile_free);
    priv->refresh_attempts = g_hash_table_new_full (g_str_hash, g_str_equal,
                                                    g_free, g_free);
    priv->max_tile_cache_size = 20;

    gtk_widget_add_events (GTK_WIDGET (object),
                           GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK |
                           GDK_POINTER_MOTION_MASK | GDK_SCROLL_MASK |
                           GDK_KEY_PRESS_MASK | GDK_KEY_RELEASE_MASK);
#ifdef HAVE_GDK_EVENT_GET_SCROLL_DELTAS
    gtk_widget_add_events (GTK_WIDGET (object), GDK_SMOOTH_SCROLL_MASK)
#endif
    gtk_widget_set_can_focus (GTK_WIDGET (object), TRUE);

    g_log_set_handler (G_LOG_DOMAIN, G_LOG_LEVEL_MASK, my_log_handler, NULL);

    /* setup signal handlers */
    g_signal_connect(object, "key_press_event",
                    G_CALLBACK(on_window_key_press), priv);
}

static char*
osm_gps_map_get_cache_base_dir(OsmGpsMapPrivate *priv)
{
    if (priv->tile_base_dir)
        return g_strdup(priv->tile_base_dir);
    return osm_gps_map_get_default_cache_directory();
}

static void
osm_gps_map_cancel_viewport_tiles (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    GHashTableIter iter;
    gpointer value;

    g_hash_table_iter_init (&iter, priv->tile_queue);
    while (g_hash_table_iter_next (&iter, NULL, &value)) {
        OsmTileQueueEntry *entry = value;

        entry->stale_cancelled = FALSE;
        entry->requeue = FALSE;
        if (entry->explicit)
            continue;

        g_cancellable_cancel (entry->cancellable);
    }
}

static void
osm_gps_map_setup(OsmGpsMap *map)
{
    const char *uri;
    OsmGpsMapPrivate *priv = map->priv;

   /* user can specify a map source ID, or a repo URI as the map source */
    uri = osm_gps_map_source_get_repo_uri(OSM_GPS_MAP_SOURCE_NULL);
    if ( priv->repo_uri == NULL ||
         (g_strcmp0(priv->repo_uri, uri) == 0 &&
          (priv->map_source == OSM_GPS_MAP_SOURCE_NULL ||
           !priv->is_constructed)) ) {
        g_debug("Using null source");
        priv->map_source = OSM_GPS_MAP_SOURCE_NULL;
        g_free(priv->repo_uri);
        priv->repo_uri = g_strdup(uri);

        if (priv->is_constructed) {
            g_free(priv->image_format);
            priv->image_format = g_strdup(
                osm_gps_map_source_get_image_format(OSM_GPS_MAP_SOURCE_NULL));
            priv->max_zoom = osm_gps_map_source_get_max_zoom(OSM_GPS_MAP_SOURCE_NULL);
            priv->min_zoom = osm_gps_map_source_get_min_zoom(OSM_GPS_MAP_SOURCE_NULL);
        }

        if (priv->null_tile)
            g_object_unref(priv->null_tile);
        priv->null_tile = gdk_pixbuf_new(GDK_COLORSPACE_RGB, FALSE, 8, 256, 256);
        gdk_pixbuf_fill(priv->null_tile, 0xcccccc00);
    }
    else if (priv->map_source > OSM_GPS_MAP_SOURCE_NULL) {
        /* check if the source given is valid */
        uri = osm_gps_map_source_get_repo_uri(priv->map_source);
        if (uri) {
            g_debug("Setting map source from ID");
            g_free(priv->repo_uri);

            priv->repo_uri = g_strdup(uri);

            g_free(priv->image_format);
            priv->image_format = g_strdup(
                osm_gps_map_source_get_image_format(priv->map_source));
            priv->max_zoom = osm_gps_map_source_get_max_zoom(priv->map_source);
            priv->min_zoom = osm_gps_map_source_get_min_zoom(priv->map_source);
        }
    }
    /* parse the source uri */
    inspect_map_uri(priv);
    priv->is_osmf_known = FALSE;
    priv->is_osmf = FALSE;
    priv->osmf_expiry_warned = FALSE;

    /* setup the tile cache */
    if ( g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_DISABLED) == 0 ) {
        g_free(priv->cache_dir);
        priv->cache_dir = NULL;
    } else if ( g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_AUTO) == 0 ) {
        char *base = osm_gps_map_get_cache_base_dir(priv);
        char *md5 = g_compute_checksum_for_string (G_CHECKSUM_MD5, priv->repo_uri, -1);
        g_free(priv->cache_dir);
        priv->cache_dir = g_strdup_printf("%s%c%s", base, G_DIR_SEPARATOR, md5);
        g_free(base);
        g_free(md5);
    } else if ( g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_FRIENDLY) == 0 ) {
        char *base = osm_gps_map_get_cache_base_dir(priv);
        const char *fname = osm_gps_map_source_get_friendly_name(priv->map_source);
        g_free(priv->cache_dir);
        priv->cache_dir = g_strdup_printf("%s%c%s", base, G_DIR_SEPARATOR, fname);
        g_free(base);
    } else {
        /* the simple case is handled in g_object_set(PROP_TILE_CACHE_DIR) */
    }
    g_debug("Cache dir: %s", priv->cache_dir);

    /* check if we are being called for a second (or more) time in the lifetime
       of the object, and if so, do some extra cleanup */
    if ( priv->is_constructed ) {
        g_debug("Setup called again in map lifetime");
        osm_gps_map_cancel_viewport_tiles(map);

        /* flush the ram cache */
        g_hash_table_remove_all(priv->tile_cache);
        g_hash_table_remove_all(priv->refresh_attempts);

        /* adjust zoom if necessary */
        if(priv->map_zoom > priv->max_zoom)
            osm_gps_map_set_zoom(map, priv->max_zoom);

        if(priv->map_zoom < priv->min_zoom)
            osm_gps_map_set_zoom(map, priv->min_zoom);

        osm_gps_map_map_redraw_idle(map);
    }
}

static GObject *
osm_gps_map_constructor (GType gtype, guint n_properties, GObjectConstructParam *properties)
{
    GObject *object;
    OsmGpsMap *map;

    /* always chain up to the parent constructor */
    object = G_OBJECT_CLASS(osm_gps_map_parent_class)->constructor(gtype, n_properties, properties);

    map = OSM_GPS_MAP(object);

    osm_gps_map_setup(map);
    map->priv->is_constructed = TRUE;

    return object;
}

static void
osm_gps_map_dispose (GObject *object)
{
    OsmGpsMap *map = OSM_GPS_MAP(object);
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->is_disposed)
        return;

    priv->is_disposed = TRUE;

    priv->is_button_down = FALSE;
    priv->is_dragging = FALSE;
    priv->drag_counter = -1;
    priv->drag_mouse_dx = 0;
    priv->drag_mouse_dy = 0;
    cancel_point_drag(priv, NULL);

    if (priv->soup_session) {
        soup_session_abort(priv->soup_session);
        g_clear_object(&priv->soup_session);
    }

    if (priv->connected_tracks) {
        GHashTableIter iter;
        gpointer key;
        g_hash_table_iter_init (&iter, priv->connected_tracks);
        while (g_hash_table_iter_next (&iter, &key, NULL))
            track_disconnect_raw (key, map);
        g_clear_pointer (&priv->connected_tracks, g_hash_table_destroy);
    }
    g_clear_object(&priv->gps_track);

    g_clear_pointer(&priv->tile_queue, g_hash_table_destroy);
    g_clear_pointer(&priv->missing_tiles, g_hash_table_destroy);
    g_clear_pointer(&priv->tile_cache, g_hash_table_destroy);
    g_clear_pointer(&priv->refresh_attempts, g_hash_table_destroy);

    /* images and layers contain GObjects which need unreffing, so free here */
    osm_gps_map_clear_images (map);
    queue_index_destroy (&priv->image_links);
    queue_index_destroy (&priv->track_links);
    queue_index_destroy (&priv->poly_links);
    g_clear_pointer(&priv->poly_track_counts, g_hash_table_destroy);
    queue_index_destroy (&priv->layer_links);
    queue_clear_gobjects (&priv->layers);
    queue_clear_gobjects (&priv->tracks);
    {
        GList *polys = priv->polygons.head;
        g_queue_init (&priv->polygons);
        for (GList *l = polys; l != NULL; l = l->next) {
            _osm_gps_map_polygon_remove_map (l->data, map);
            g_signal_handlers_disconnect_by_func (l->data, G_CALLBACK (on_polygon_changed), map);
        }
        g_list_free_full (polys, g_object_unref);
    }

    g_clear_pointer (&priv->pixmap, cairo_surface_destroy);
    g_clear_object (&priv->null_tile);
    g_clear_handle_id (&priv->idle_map_redraw, g_source_remove);
    g_clear_handle_id (&priv->drag_expose_source, g_source_remove);

    g_clear_pointer(&priv->gps, g_free);


    G_OBJECT_CLASS (osm_gps_map_parent_class)->dispose (object);
}

static void
osm_gps_map_finalize (GObject *object)
{
    OsmGpsMap *map = OSM_GPS_MAP(object);
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->tile_dir)
        g_free(priv->tile_dir);

    g_free(priv->tile_base_dir);

    if (priv->cache_dir)
        g_free(priv->cache_dir);

    g_free(priv->repo_uri);
    g_free(priv->proxy_uri);
    g_free(priv->user_agent);
    g_free(priv->image_format);

    G_OBJECT_CLASS (osm_gps_map_parent_class)->finalize (object);
}

static void
osm_gps_map_set_property (GObject *object, guint prop_id, const GValue *value, GParamSpec *pspec)
{
    g_return_if_fail (OSM_GPS_MAP_IS_MAP (object));
    OsmGpsMap *map = OSM_GPS_MAP(object);
    OsmGpsMapPrivate *priv = map->priv;

    switch (prop_id)
    {
        case PROP_AUTO_CENTER:
            priv->map_auto_center_enabled = g_value_get_boolean (value);
            break;
        case PROP_RECORD_TRIP_HISTORY:
            priv->trip_history_record_enabled = g_value_get_boolean (value);
            break;
        case PROP_SHOW_TRIP_HISTORY:
            priv->trip_history_show_enabled = g_value_get_boolean (value);
            break;
        case PROP_AUTO_DOWNLOAD:
            priv->map_auto_download_enabled = g_value_get_boolean (value);
            break;
        case PROP_REPO_URI:
            g_free(priv->repo_uri);
            priv->repo_uri = g_value_dup_string (value);
            break;
        case PROP_PROXY_URI: {
            const gchar *proxy_uri = g_value_get_string (value);
            g_clear_pointer (&priv->proxy_uri, g_free);
            if (proxy_uri && *proxy_uri) {
                if (g_uri_is_valid (proxy_uri, G_URI_FLAGS_NONE, NULL)) {
                    priv->proxy_uri = g_strdup (proxy_uri);
                    g_debug("Setting proxy server");

                    GProxyResolver *resolver = g_simple_proxy_resolver_new(priv->proxy_uri, NULL);
                    soup_session_set_proxy_resolver(priv->soup_session, resolver);
                    g_object_unref(resolver);
                } else {
                    g_warning ("Invalid proxy-uri");
                }
            }
            break;
        }
        case PROP_USER_AGENT:
            g_free(priv->user_agent);
            if ( g_value_get_string(value) ) {
                priv->user_agent = g_value_dup_string (value);
                gchar *full_user_agent = g_strdup_printf("%s %s",
                                                         USER_AGENT,
                                                         priv->user_agent);
                soup_session_set_user_agent(priv->soup_session, full_user_agent);
                g_free(full_user_agent);
            } else {
                priv->user_agent = NULL;
                soup_session_set_user_agent(priv->soup_session, USER_AGENT);
            }
            break;
        case PROP_TILE_CACHE_DIR:
            if ( g_value_get_string(value) ) {
                g_free(priv->tile_dir);
                priv->tile_dir = g_value_dup_string (value);
                if (g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_DISABLED) == 0) {
                    g_clear_pointer(&priv->cache_dir, g_free);
                } else if ((g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_AUTO) == 0) ||
                           (g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_FRIENDLY) == 0)) {
                    /* this case is handled by osm_gps_map_setup */
                } else {
                    g_free(priv->cache_dir);
                    priv->cache_dir = g_strdup(priv->tile_dir);
                    g_debug("Cache dir: %s", priv->cache_dir);
                }
            } else {
                g_free(priv->tile_dir);
                priv->tile_dir = g_strdup(OSM_GPS_MAP_CACHE_DISABLED);
                g_clear_pointer(&priv->cache_dir, g_free);
            }
            break;
        case PROP_TILE_CACHE_BASE_DIR:
            g_free(priv->tile_base_dir);
            priv->tile_base_dir = g_value_dup_string (value);
            break;
        case PROP_TILE_CACHE_EXPIRY: {
            guint new_expiry = g_value_get_uint (value);
            if (priv->tile_cache_expiry != new_expiry) {
                priv->tile_cache_expiry = new_expiry;
                priv->osmf_expiry_warned = FALSE;
                if (priv->is_constructed && new_expiry > 0)
                    osm_gps_map_map_redraw_idle (map);
            }
            } break;
        case PROP_TILE_ZOOM_OFFSET:
            priv->tile_zoom_offset = g_value_get_int (value);
            break;
        case PROP_ZOOM:
            priv->map_zoom = g_value_get_int (value);
            break;
        case PROP_MAX_ZOOM:
            priv->max_zoom = g_value_get_int (value);
            break;
        case PROP_MIN_ZOOM:
            priv->min_zoom = g_value_get_int (value);
            break;
        case PROP_MAP_X:
            priv->map_x = g_value_get_int (value);
            center_coord_update(map);
            break;
        case PROP_MAP_Y:
            priv->map_y = g_value_get_int (value);
            center_coord_update(map);
            break;
        case PROP_GPS_TRACK_WIDTH:
            priv->gps_track_width = g_value_get_float (value);
            if (priv->gps_track) {
                gfloat current = priv->gps_track_width;
                g_object_get (priv->gps_track, "line-width", &current, NULL);
                if (current != priv->gps_track_width)
                    g_object_set (priv->gps_track,
                            "line-width", priv->gps_track_width,
                            NULL);
            }
            break;
        case PROP_GPS_POINT_R1:
            priv->ui_gps_point_inner_radius = g_value_get_int (value);
            break;
        case PROP_GPS_POINT_R2:
            priv->ui_gps_point_outer_radius = g_value_get_int (value);
            break;
        case PROP_MAP_SOURCE: {
            gint old = priv->map_source;
            priv->map_source = g_value_get_int (value);
            if (priv->is_constructed &&
                priv->map_source == OSM_GPS_MAP_SOURCE_NULL &&
                (old != OSM_GPS_MAP_SOURCE_NULL ||
                 g_strcmp0(priv->repo_uri,
                           osm_gps_map_source_get_repo_uri(OSM_GPS_MAP_SOURCE_NULL)) != 0)) {
                g_free(priv->repo_uri);
                priv->repo_uri = g_strdup(
                    osm_gps_map_source_get_repo_uri(OSM_GPS_MAP_SOURCE_NULL));
                osm_gps_map_setup(map);
            }
            else if(old >= OSM_GPS_MAP_SOURCE_NULL &&
               priv->map_source != old &&
               priv->map_source >= OSM_GPS_MAP_SOURCE_NULL &&
               priv->map_source <= OSM_GPS_MAP_SOURCE_LAST) {

                /* we now have to switch the entire map */
                osm_gps_map_setup(map);

            } } break;
        case PROP_IMAGE_FORMAT:
            g_free(priv->image_format);
            priv->image_format = g_value_dup_string (value);
            break;
        case PROP_DRAG_LIMIT:
            priv->drag_limit = g_value_get_int (value);
            break;
        case PROP_AUTO_CENTER_THRESHOLD:
            priv->map_auto_center_threshold = g_value_get_float (value);
            break;
        case PROP_SHOW_GPS_POINT:
            priv->gps_point_enabled = g_value_get_boolean (value);
            break;
        default:
            G_OBJECT_WARN_INVALID_PROPERTY_ID (object, prop_id, pspec);
            break;
    }
}

static void
osm_gps_map_get_property (GObject *object, guint prop_id, GValue *value, GParamSpec *pspec)
{
    g_return_if_fail (OSM_GPS_MAP_IS_MAP (object));
    OsmGpsMap *map = OSM_GPS_MAP(object);
    OsmGpsMapPrivate *priv = map->priv;

    switch (prop_id)
    {
        case PROP_AUTO_CENTER:
            g_value_set_boolean(value, priv->map_auto_center_enabled);
            break;
        case PROP_RECORD_TRIP_HISTORY:
            g_value_set_boolean(value, priv->trip_history_record_enabled);
            break;
        case PROP_SHOW_TRIP_HISTORY:
            g_value_set_boolean(value, priv->trip_history_show_enabled);
            break;
        case PROP_AUTO_DOWNLOAD:
            g_value_set_boolean(value, priv->map_auto_download_enabled);
            break;
        case PROP_REPO_URI:
            g_value_set_string(value, priv->repo_uri);
            break;
        case PROP_PROXY_URI:
            g_value_set_string(value, priv->proxy_uri);
            break;
        case PROP_USER_AGENT:
            g_value_set_string(value, priv->user_agent);
            break;
        case PROP_TILE_CACHE_DIR:
            g_value_set_string(value, priv->cache_dir);
            break;
        case PROP_TILE_CACHE_BASE_DIR:
            g_value_set_string(value, priv->tile_base_dir);
            break;
        case PROP_TILE_CACHE_EXPIRY:
            g_value_set_uint(value, priv->tile_cache_expiry);
            break;
        case PROP_TILE_ZOOM_OFFSET:
            g_value_set_int(value, priv->tile_zoom_offset);
            break;
        case PROP_ZOOM:
            g_value_set_int(value, priv->map_zoom);
            break;
        case PROP_MAX_ZOOM:
            g_value_set_int(value, priv->max_zoom);
            break;
        case PROP_MIN_ZOOM:
            g_value_set_int(value, priv->min_zoom);
            break;
        case PROP_LATITUDE:
            g_value_set_float(value, rad2deg(priv->center_rlat));
            break;
        case PROP_LONGITUDE:
            g_value_set_float(value, rad2deg(priv->center_rlon));
            break;
        case PROP_MAP_X:
            g_value_set_int(value, priv->map_x);
            break;
        case PROP_MAP_Y:
            g_value_set_int(value, priv->map_y);
            break;
        case PROP_TILES_QUEUED:
            g_value_set_int(value, priv->tile_queue ? g_hash_table_size(priv->tile_queue) : 0);
            break;
        case PROP_GPS_TRACK_WIDTH: {
            gfloat f = priv->gps_track_width;
            if (priv->gps_track)
                g_object_get (priv->gps_track, "line-width", &f, NULL);
            g_value_set_float (value, f);
            } break;
        case PROP_GPS_POINT_R1:
            g_value_set_int(value, priv->ui_gps_point_inner_radius);
            break;
        case PROP_GPS_POINT_R2:
            g_value_set_int(value, priv->ui_gps_point_outer_radius);
            break;
        case PROP_MAP_SOURCE:
            g_value_set_int(value, priv->map_source);
            break;
        case PROP_IMAGE_FORMAT:
            g_value_set_string(value, priv->image_format);
            break;
        case PROP_DRAG_LIMIT:
            g_value_set_int(value, priv->drag_limit);
            break;
        case PROP_AUTO_CENTER_THRESHOLD:
            g_value_set_float(value, priv->map_auto_center_threshold);
            break;
        case PROP_SHOW_GPS_POINT:
            g_value_set_boolean(value, priv->gps_point_enabled);
            break;
        default:
            G_OBJECT_WARN_INVALID_PROPERTY_ID (object, prop_id, pspec);
            break;
    }
}

static gboolean
osm_gps_map_scroll_event (GtkWidget *widget, GdkEventScroll  *event)
{
    OsmGpsMap *map;
    OsmGpsMapPrivate *priv;
    OsmGpsMapPoint *pt;
    GtkAllocation allocation;
    float lat, lon, c_lat;
    double half_world, center_px, cursor_px, dx_px;

    map = OSM_GPS_MAP(widget);
    priv = map->priv;
    pt = osm_gps_map_point_new_degrees(0.0,0.0);
    /* arguably we could use get_event_location here, but I'm not convinced it
    is forward compatible to cast between GdkEventScroll and GtkEventButton */
    osm_gps_map_convert_screen_to_geographic(map, event->x, event->y, pt);
    osm_gps_map_point_get_degrees (pt, &lat, &lon);

    c_lat = rad2deg(priv->center_rlat);
    gtk_widget_get_allocation (widget, &allocation);
    half_world = (double)world_width_px (priv->map_zoom) / 2.0;
    center_px = (double)priv->map_x + (double)allocation.width / 2.0;
    cursor_px = (double)priv->map_x - EXTRA_BORDER + event->x;
    dx_px = cursor_px - center_px;

    if ((event->direction == GDK_SCROLL_UP) && (priv->map_zoom < priv->max_zoom)) {
        double new_px = center_px + dx_px / 2.0;
        lat = c_lat + ((lat - c_lat)/2.0);
        lon = rad2deg (wrap_rlon (((new_px - half_world) * M_PI) / half_world));
        osm_gps_map_set_center_and_zoom(map, lat, lon, priv->map_zoom+1);
    } else if ((event->direction == GDK_SCROLL_DOWN) && (priv->map_zoom > priv->min_zoom)) {
        double new_px = center_px - dx_px;
        lat = c_lat + ((c_lat - lat)*1.0);
        lon = rad2deg (wrap_rlon (((new_px - half_world) * M_PI) / half_world));
        osm_gps_map_set_center_and_zoom(map, lat, lon, priv->map_zoom-1);
    }

    osm_gps_map_point_free (pt);

    return FALSE;
}

static void
begin_point_interaction (OsmGpsMap *map, OsmGpsMapTrack *track, OsmGpsMapPoint *point,
                         gboolean path_clickable, gboolean path_editable)
{
    OsmGpsMapPrivate *priv = map->priv;
    priv->is_button_down = TRUE;
    priv->drag_point = point;
    priv->drag_track = track;
    /*
     * If the track/polygon is clickable mark this point as clicked and track
     * if the mouse is not moved (too far). When only editable mark this point
     * as dragging right away.
     */
    if (path_clickable) {
        priv->is_clicked_point = TRUE;
        priv->clicked_point_editable = path_editable ? 1 : 0;
    } else {
        priv->is_dragging_point = TRUE;
    }
    osm_gps_map_map_redraw (map);
}

static void
insert_breaker_point (OsmGpsMap *map, OsmGpsMapTrack *track, gboolean path_clickable,
                      gint ptx, int pty, int ctr)
{
    OsmGpsMapPrivate *priv = map->priv;
    OsmGpsMapPoint newpoint = {0};

    g_object_ref (map);
    g_object_ref (track);
    osm_gps_map_convert_screen_to_geographic (map, ptx, pty, &newpoint);
    osm_gps_map_track_insert_point (track, &newpoint, ctr);
    /*
     * Also emit the point-clicked signal when a breaker has been clicked,
     * but after the new point has been created.
     */
    if (path_clickable && !priv->is_disposed) {
        OsmGpsMapPoint *inserted = osm_gps_map_track_get_point (track, ctr);
        if (inserted &&
            inserted->rlat == newpoint.rlat &&
            inserted->rlon == newpoint.rlon)
            g_signal_emit_by_name (track, "point-clicked", inserted);
    }
    if (!priv->is_disposed)
        osm_gps_map_map_redraw (map);
    g_object_unref (track);
    g_object_unref (map);
}

static gboolean
osm_gps_map_button_press (GtkWidget *widget, GdkEventButton *event)
{
    OsmGpsMap *map = OSM_GPS_MAP(widget);
    OsmGpsMapPrivate *priv = map->priv;

    if (event->button == 1 && !priv->is_dragging_point)
    {
        if (priv->drag_expose_source != 0) {
            g_source_remove (priv->drag_expose_source);
            priv->drag_expose_source = 0;
        }
        if (priv->drag_mouse_dx || priv->drag_mouse_dy)
            gtk_widget_queue_draw (widget);
        priv->is_button_down = FALSE;
        priv->is_dragging = FALSE;
        priv->is_clicked_point = FALSE;
        priv->clicked_point_editable = FALSE;
        priv->drag_point = NULL;
        priv->drag_track = NULL;
        priv->drag_counter = -1;
        priv->drag_mouse_dx = 0;
        priv->drag_mouse_dy = 0;
    }

    if (priv->layers.head)
    {
        GList *layers = layers_snapshot (priv);
        GList *list;
        gboolean handled = FALSE;

        g_object_ref (map);
        for (list = layers; list != NULL; list = list->next)
        {
            if (!queue_index_contains (&priv->layer_links, list->data))
                continue;
            if (osm_gps_map_layer_button_press(list->data, map, event)) {
                handled = TRUE;
                break;
            }
            if (priv->is_disposed)
                break;
        }
        g_list_free_full (layers, g_object_unref);
        if (priv->is_disposed || handled) {
            g_object_unref (map);
            return FALSE;
        }
        g_object_unref (map);
    }

    if(event->button == 1)
    {
        GtkAllocation allocation;
        gint64 world_px = world_width_px (priv->map_zoom);
        gint64 map_x0 = (gint64)priv->map_x - EXTRA_BORDER;
        int map_y0 = priv->map_y - EXTRA_BORDER;
        gint64 center_x;
        gtk_widget_get_allocation (widget, &allocation);
        center_x = (gint64)allocation.width / 2 + EXTRA_BORDER;

        GList* tracks = priv->tracks.head;
        priv->clicked_x = event->x;
        priv->clicked_y = event->y;
        while(tracks)
        {
            OsmGpsMapTrack* track = tracks->data;
            gboolean path_editable = FALSE;
            gboolean path_clickable = FALSE;
            g_object_get(track, "editable", &path_editable, NULL);
            g_object_get(track, "clickable", &path_clickable, NULL);
            if(path_editable || path_clickable)
            {
                GSList* points = osm_gps_map_track_get_points(track);
                int ctr = 0;
                gint64 last_x = 0;
                int last_y = 0;
                float last_lon = 0;
                while(points)
                {
                    //if the mouse has gone down on a point, start dragging it
                    gint64 cx;
                    int cy;
                    OsmGpsMapPoint* point = (OsmGpsMapPoint*)points->data;
                    cx = osm_gps_map_lon_to_screen_x (map, point->rlon, map_x0, center_x, world_px) +
                         priv->drag_mouse_dx;
                    cy = lat2pixel(priv->map_zoom, point->rlat) - map_y0 + priv->drag_mouse_dy;

                    double dx = event->x - (double)cx;
                    double dy = event->y - cy;
                    double dist_sqrd = dx * dx + dy * dy;
                    if(dist_sqrd <= ((DOT_RADIUS + 1) * (DOT_RADIUS + 1)))
                    {
                        begin_point_interaction (map, track, point, path_clickable, path_editable);
                        return FALSE;
                    }

                    /* When the path is not editable go to the next interation,
                     * because the rest of this loop is only used in the case
                     * the path is editable.
                     */
                    if(!path_editable)
                    {
                        points = points->next;
                        ctr++;
                        continue;
                    }

                    //add a new point if a 'breaker' has been clicked
                    if(ctr != 0)
                    {
                        gint64 ptx;
                        int pty = (last_y+cy)/2;
                        if (fabs((double)point->rlon - (double)last_lon) > (double)(float)M_PI) {
                            float midpoint_lon = (point->rlon + last_lon) / 2.0f;
                            midpoint_lon += (midpoint_lon > 0 ||
                                             (midpoint_lon == 0 && priv->center_rlon < 0)) ? -M_PI : M_PI;
                            ptx = osm_gps_map_lon_to_screen_x (map, midpoint_lon, map_x0, center_x, world_px) +
                                  priv->drag_mouse_dx;
                        } else {
                            gint64 mid_unwrapped = last_x + wrap_dx_i64 (cx - last_x, world_px) / 2;
                            ptx = center_x + priv->drag_mouse_dx +
                                  wrap_dx_i64 (mid_unwrapped - (center_x + priv->drag_mouse_dx), world_px);
                        }
                        dx = event->x - (double)ptx;
                        dy = event->y - pty;
                        dist_sqrd = dx * dx + dy * dy;
                        if(dist_sqrd <= ((DOT_RADIUS + 1) * (DOT_RADIUS + 1)))
                        {
                            insert_breaker_point (map, track, path_clickable, (gint)ptx, pty, ctr);
                            return FALSE;
                        }
                    }

                    last_x = cx;
                    last_y = cy;
                    last_lon = point->rlon;
                    points = points->next;
                    ctr++;
                }
            }
            tracks = tracks->next;
        }

        GList* polys = priv->polygons.head;
        while(polys)
        {
            OsmGpsMapPolygon* poly = polys->data;
            gboolean path_editable = FALSE;
            gboolean breakable = TRUE;
            gboolean path_clickable = FALSE;
            OsmGpsMapTrack* track = osm_gps_map_polygon_get_track(poly);
            if (!track) {
                polys = polys->next;
                continue;
            }
            g_object_get(poly, "editable", &path_editable, NULL);
            g_object_get(poly, "breakable", &breakable, NULL);
            g_object_get(poly, "clickable", &path_clickable, NULL);
            if(path_editable || path_clickable)
            {
                GSList* points = osm_gps_map_track_get_points(track);
                gint64 shift_x = points ? osm_gps_map_polygon_shift_x (map, points, map_x0, center_x, world_px) : 0;
                int ctr = 0;
                gint64 prev_px = 0, last_x = 0;
                int last_y = 0;
                gint64 first_x = 0; int first_y = 0;
                while(points)
                {
                    //if the mouse has gone down on a point, start dragging it
                    gint64 px, cx;
                    int cy;
                    OsmGpsMapPoint* point = (OsmGpsMapPoint*)points->data;
                    px = (gint64)lon2pixel(priv->map_zoom, point->rlon);
                    if (ctr == 0)
                        prev_px = px;
                    else {
                        px = prev_px + wrap_dx_i64 (px - prev_px, world_px);
                        prev_px = px;
                    }
                    cx = px - map_x0 + shift_x + priv->drag_mouse_dx;
                    cy = lat2pixel(priv->map_zoom, point->rlat) - map_y0 + priv->drag_mouse_dy;

                    double dx = event->x - (double)cx;
                    double dy = event->y - cy;
                    double dist_sqrd = dx * dx + dy * dy;
                    if(dist_sqrd <= ((DOT_RADIUS + 1) * (DOT_RADIUS + 1)))
                    {
                        begin_point_interaction (map, track, point, path_clickable, path_editable);
                        return FALSE;
                    }

                    /* When the path is not editable go to the next interation,
                     * because the rest of this loop is only used in the case
                     * the path is editable.
                     */
                    if(!path_editable)
                    {
                        points = points->next;
                        ctr++;
                        continue;
                    }

                    //add a new point if a 'breaker' has been clicked
                    if((ctr != 0) && (breakable))
                    {
                        gint64 ptx = (last_x+cx)/2;
                        int pty = (last_y+cy)/2;
                        dx = event->x - (double)ptx;
                        dy = event->y - pty;
                        dist_sqrd = dx * dx + dy * dy;
                        if(dist_sqrd <= ((DOT_RADIUS + 1) * (DOT_RADIUS + 1)))
                        {
                            insert_breaker_point (map, track, path_clickable, (gint)ptx, pty, ctr);
                            return FALSE;
                        }
                    }
                    else
                    {
                        first_x = cx; first_y = cy;
                    }

                    last_x = cx;
                    last_y = cy;
                    points = points->next;
                    ctr++;
                }

                if (path_editable && ctr > 0 && breakable)
                {
                    gint64 ptx = (last_x + first_x)/2;
                    int pty = (last_y+first_y)/2;
                    double dx = event->x - (double)ptx;
                    double dy = event->y - pty;
                    double dist_sqrd = dx * dx + dy * dy;
                    if(dist_sqrd <= ((DOT_RADIUS + 1) * (DOT_RADIUS + 1)))
                    {
                        insert_breaker_point (map, track, path_clickable, (gint)ptx, pty, ctr);
                        return FALSE;
                    }
                }
            }
            polys = polys->next;
        }
    }

    priv->is_button_down = TRUE;
    priv->drag_counter = 0;
    priv->drag_start_mouse_x = (int) event->x;
    priv->drag_start_mouse_y = (int) event->y;
    priv->drag_start_map_x = priv->map_x;
    priv->drag_start_map_y = priv->map_y;

    return FALSE;
}

static gboolean
osm_gps_map_button_release (GtkWidget *widget, GdkEventButton *event)
{
    OsmGpsMap *map = OSM_GPS_MAP(widget);
    OsmGpsMapPrivate *priv = map->priv;

    if(!priv->is_button_down)
        return FALSE;

    if (priv->is_dragging)
    {
        gint64 raw_new_x;
        int new_x, new_y;

        priv->is_dragging = FALSE;

        raw_new_x = (gint64)priv->map_x +
            ((gint64)priv->drag_start_mouse_x - (int) event->x);
        new_x = osm_gps_map_bound_map_x (priv, raw_new_x);
        new_y = priv->map_y +
            (priv->drag_start_mouse_y - (int) event->y);

        if (raw_new_x != priv->map_x || new_y != priv->map_y)
        {
            gpointer alive = map;
            priv->map_x = new_x;
            priv->map_y = new_y;
            priv->drag_mouse_dx = 0;
            priv->drag_mouse_dy = 0;

            g_object_add_weak_pointer(G_OBJECT(map), &alive);
            center_coord_update(map);
            if (!alive)
                return FALSE;
            g_object_remove_weak_pointer(G_OBJECT(map), &alive);
            if (priv->is_disposed)
                return FALSE;

            osm_gps_map_map_redraw_idle(map);
        }
        else if (priv->drag_mouse_dx || priv->drag_mouse_dy)
        {
            priv->drag_mouse_dx = 0;
            priv->drag_mouse_dy = 0;
            gtk_widget_queue_draw(widget);
        }
    }

    if(priv->is_dragging_point)
    {
        if (event->button != 1)
            return FALSE;
        OsmGpsMapTrack *drag_track = priv->drag_track;
        OsmGpsMapPoint *drag_point = priv->drag_point;
        int idx = g_slist_index (osm_gps_map_track_get_points (drag_track), drag_point);

        priv->is_dragging_point = FALSE;
        priv->clicked_point_editable = FALSE;
        priv->drag_point = NULL;
        priv->drag_track = NULL;
        priv->drag_counter = -1;
        priv->is_button_down = FALSE;
        g_object_ref (drag_track);
        osm_gps_map_convert_screen_to_geographic(map, event->x, event->y, drag_point);
        g_signal_emit_by_name(drag_track, "point-changed", idx);
        g_object_unref (drag_track);
        return FALSE;
    }

    if(priv->is_clicked_point)
    {
        if (event->button != 1)
            return FALSE;
        OsmGpsMapTrack *drag_track = priv->drag_track;
        OsmGpsMapPoint *drag_point = priv->drag_point;
        gboolean editable = priv->clicked_point_editable;
        int dx = (int)event->x - priv->clicked_x;
        int dy = (int)event->y - priv->clicked_y;
        int dist2 = dx * dx + dy * dy;
        gboolean within_threshold;

        if (editable) {
            int limit = priv->drag_limit;
            within_threshold = (limit > 0) ? (dist2 < limit * limit) : (dist2 == 0);
        } else {
            int limit = MAX (priv->drag_limit, DOT_RADIUS + 1);
            within_threshold = (dist2 <= limit * limit);
        }

        priv->is_clicked_point = FALSE;
        priv->clicked_point_editable = FALSE;
        priv->drag_point = NULL;
        priv->drag_track = NULL;
        priv->drag_counter = -1;
        priv->is_button_down = FALSE;
        if (within_threshold) {
            g_object_ref (drag_track);
            g_signal_emit_by_name(drag_track, "point-clicked", drag_point);
            g_object_unref (drag_track);
        }
        return FALSE;
    }

    priv->drag_counter = -1;
    priv->is_button_down = FALSE;

    return FALSE;
}

static gboolean
osm_gps_map_idle_expose (GtkWidget *widget)
{
    OsmGpsMapPrivate *priv = OSM_GPS_MAP(widget)->priv;
    priv->drag_expose_source = 0;
    gtk_widget_queue_draw (widget);
    return FALSE;
}

static gboolean
osm_gps_map_motion_notify (GtkWidget *widget, GdkEventMotion  *event)
{
    GdkModifierType state;
    OsmGpsMap *map = OSM_GPS_MAP(widget);
    OsmGpsMapPrivate *priv = map->priv;
    gint x, y;

    if(!priv->is_button_down)
        return FALSE;

    if (event->is_hint)
    {
        // gdk_window_get_pointer (event->window, &x, &y, &state);

#if GTK_CHECK_VERSION(3, 20, 0)
        // TODO: check if we can use gtk_widget_get_display(widget) instead of default
        GdkDevice* pointer = gdk_seat_get_pointer(gdk_display_get_default_seat(gdk_display_get_default()));
#else
        GdkDevice* pointer = gdk_device_manager_get_client_pointer(gdk_display_get_device_manager( gdk_display_get_default()));
#endif

        gdk_window_get_device_position( event->window, pointer, &x, &y, &state);
    }
    else
    {
        x = event->x;
        y = event->y;
        state = event->state;
    }

    // are we being dragged
    if (!(state & GDK_BUTTON1_MASK)) {
        priv->is_button_down = FALSE;
        priv->is_dragging = FALSE;
        priv->is_dragging_point = FALSE;
        priv->is_clicked_point = FALSE;
        priv->clicked_point_editable = FALSE;
        priv->drag_point = NULL;
        priv->drag_track = NULL;
        priv->drag_counter = -1;
        if (priv->drag_mouse_dx || priv->drag_mouse_dy) {
            priv->drag_mouse_dx = 0;
            priv->drag_mouse_dy = 0;
            gtk_widget_queue_draw(widget);
        }
        return FALSE;
    }

    if(priv->is_clicked_point)
    {
        int dx = x - priv->clicked_x;
        int dy = y - priv->clicked_y;
        int dist2 = dx * dx + dy * dy;

        if (priv->clicked_point_editable)
        {
            int limit = priv->drag_limit;
            if ((limit > 0 && dist2 >= limit * limit) || (limit <= 0 && dist2 > 0))
            {
                priv->is_dragging_point = TRUE;
                priv->is_clicked_point = FALSE;
                priv->clicked_point_editable = FALSE;
            }
            else
            {
                return FALSE;
            }
        }
        else
        {
            int limit = MAX (priv->drag_limit, DOT_RADIUS + 1);
            if (dist2 > limit * limit)
                cancel_point_drag (priv, NULL);
            return FALSE;
        }
    }

    if(priv->is_dragging_point)
    {
        osm_gps_map_convert_screen_to_geographic(map, x, y, priv->drag_point);
        osm_gps_map_map_redraw_idle(map);
        return FALSE;
    }

    if (priv->drag_counter < 0)
        return FALSE;

    /* not yet dragged far enough? */
    if(!priv->drag_counter &&
            ( (x - priv->drag_start_mouse_x) * (x - priv->drag_start_mouse_x) +
              (y - priv->drag_start_mouse_y) * (y - priv->drag_start_mouse_y) <
              priv->drag_limit*priv->drag_limit))
        return FALSE;

    priv->drag_counter++;

    priv->is_dragging = TRUE;

    if (priv->map_auto_center_enabled) {
        gpointer alive = map;
        g_object_add_weak_pointer(G_OBJECT(map), &alive);
        g_object_set(G_OBJECT(widget), "auto-center", FALSE, NULL);
        if (!alive)
            return FALSE;
        g_object_remove_weak_pointer(G_OBJECT(map), &alive);
        if (priv->is_disposed || !priv->is_dragging)
            return FALSE;
    }

    priv->drag_mouse_dx = x - priv->drag_start_mouse_x;
    priv->drag_mouse_dy = y - priv->drag_start_mouse_y;

    /* Keep the pending offset live and ask for a redraw once the drag has
     * moved far enough to expose new tiles. The redraw folds the accumulated
     * offset into the map origin and re-anchors before painting. */
    if (osm_gps_map_drag_exposes_tiles (map))
        osm_gps_map_map_redraw_idle(map);

    /* instead of redrawing directly just add an idle function */
    if (!priv->drag_expose_source)
        priv->drag_expose_source =
            g_idle_add ((GSourceFunc)osm_gps_map_idle_expose, widget);

    return FALSE;
}

static gboolean
osm_gps_map_configure (GtkWidget *widget, GdkEventConfigure *event)
{
    int w,h;
    GdkWindow *window;
    OsmGpsMap *map = OSM_GPS_MAP(widget);
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->pixmap)
        cairo_surface_destroy (priv->pixmap);

    w = gtk_widget_get_allocated_width (widget);
    h = gtk_widget_get_allocated_height (widget);
    window = gtk_widget_get_window(widget);

    priv->pixmap = gdk_window_create_similar_surface (
                        window,
                        CAIRO_CONTENT_COLOR,
                        w + EXTRA_BORDER * 2,
                        h + EXTRA_BORDER * 2);

    // pixel_x,y, offsets
    gint pixel_x = lon2pixel(priv->map_zoom, priv->center_rlon);
    gint pixel_y = lat2pixel(priv->map_zoom, priv->center_rlat);

    priv->map_x = pixel_x - w/2;
    priv->map_y = pixel_y - h/2;

    g_object_ref (map);
    osm_gps_map_map_redraw(OSM_GPS_MAP(widget));
    if (!priv->is_disposed)
        g_signal_emit_by_name(widget, "changed");
    g_object_unref (map);

    return FALSE;
}

static gboolean
osm_gps_map_draw (GtkWidget *widget, cairo_t *cr)
{
    OsmGpsMap *map = OSM_GPS_MAP(widget);
    OsmGpsMapPrivate *priv = map->priv;

    if (!priv->drag_mouse_dx && !priv->drag_mouse_dy) {
        cairo_set_source_surface (cr, priv->pixmap, 0, 0);
    } else {
        cairo_set_source_surface (cr, priv->pixmap,
            priv->drag_mouse_dx - EXTRA_BORDER,
            priv->drag_mouse_dy - EXTRA_BORDER);
    }

    cairo_paint (cr);

    if (priv->layers.head) {
        GList *layers = layers_snapshot (priv);
        GList *list;

        g_object_ref (map);
        for (list = layers; list != NULL; list = list->next) {
            if (!queue_index_contains (&priv->layer_links, list->data))
                continue;
            osm_gps_map_layer_draw(list->data, map, cr);
            if (priv->is_disposed)
                break;
        }
        g_list_free_full (layers, g_object_unref);
        g_object_unref (map);
    }

    return FALSE;
}

static void
osm_gps_map_class_init (OsmGpsMapClass *klass)
{
    GObjectClass* object_class;
    GtkWidgetClass *widget_class;

    object_class = G_OBJECT_CLASS (klass);
    object_class->dispose = osm_gps_map_dispose;
    object_class->finalize = osm_gps_map_finalize;
    object_class->constructor = osm_gps_map_constructor;
    object_class->set_property = osm_gps_map_set_property;
    object_class->get_property = osm_gps_map_get_property;

    widget_class = GTK_WIDGET_CLASS (klass);
    widget_class->map = osm_gps_map_widget_map;
    widget_class->unmap = osm_gps_map_widget_unmap;
    widget_class->draw = osm_gps_map_draw;
    widget_class->configure_event = osm_gps_map_configure;
    widget_class->button_press_event = osm_gps_map_button_press;
    widget_class->button_release_event = osm_gps_map_button_release;
    widget_class->motion_notify_event = osm_gps_map_motion_notify;
    widget_class->scroll_event = osm_gps_map_scroll_event;
    //widget_class->get_preferred_width = osm_gps_map_get_preferred_width;
    //widget_class->get_preferred_height = osm_gps_map_get_preferred_height;

    /* default implementation of draw_gps_point */
    klass->draw_gps_point = osm_gps_map_draw_gps_point;

    g_object_class_install_property (object_class,
                                     PROP_AUTO_CENTER,
                                     g_param_spec_boolean ("auto-center",
                                                           "auto center",
                                                           "map auto center",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_AUTO_CENTER_THRESHOLD,
                                     g_param_spec_float ("auto-center-threshold",
                                                         "auto center threshold",
                                                         "the amount of the window the gps point must move before auto centering",
                                                         0.0, /* minimum property value */
                                                         1.0, /* maximum property value */
                                                         0.25,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_RECORD_TRIP_HISTORY,
                                     g_param_spec_boolean ("record-trip-history",
                                                           "record trip history",
                                                           "should all gps points be recorded in a trip history",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_SHOW_TRIP_HISTORY,
                                     g_param_spec_boolean ("show-trip-history",
                                                           "show trip history",
                                                           "should the recorded trip history be shown on the map",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    /**
     * OsmGpsMap:show-gps-point:
     *
     * Controls whether the current gps point is shown on the map. Note that
     * for derived classes that implement the draw_gps_point vfunc, if this
     * property is %FALSE
     **/
    g_object_class_install_property (object_class,
                                     PROP_SHOW_GPS_POINT,
                                     g_param_spec_boolean ("show-gps-point",
                                                           "show gps point",
                                                           "should the current gps point be shown on the map",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_AUTO_DOWNLOAD,
                                     g_param_spec_boolean ("auto-download",
                                                           "auto download",
                                                           "map auto download",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    /**
     * OsmGpsMap:repo-uri:
     *
     * A URI string which defines the location and format to fetch tiles
     * for the map. The string is of the format
     * "http://tile.openstreetmap.org/&num;Z/&num;X/&num;Y.png". Characters
     * that begin with &num; are treated as tokens and replaced according to
     * the following rules;
     *
     * <itemizedlist>
     * <listitem>
     * <para>
     * \#X - X-tile, slippy map format
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#Y - Y-tile, slippy map format, mercator projection
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#Z - Zoom level, where min_zoom &gt;= zoom &lt;= max_zoom
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#S - Zoom level, where -max_zoom &gt;= (zoom-max_zoom) &lt;= min_zoom
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#Q - Quad tree format, set of "qrts"
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#Q0 - Quad tree format, set of "0123"
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#YS - Not Implemented
     * </para>
     * </listitem>
     * <listitem>
     * <para>
     * \#R - Random integer in range [0,4]
     * </para>
     * </listitem>
     * </itemizedlist>
     *
     * <note>
     * <para>
     * If you do not wish to use the default map tiles (provided by OpenStreeMap)
     * it is recommened that you use one of the predefined map sources, and thus
     * you should construct the map by setting #OsmGpsMap:map-source and not
     * #OsmGpsMap:repo-uri. The #OsmGpsMap:repo-uri property is primarily
     * designed for applications that wish complete control of tile repository
     * management, or wish to use #OsmGpsMap with a tile repository it does not
     * explicitly support.
     * </para>
     * </note>
     **/
    g_object_class_install_property (object_class,
                                     PROP_REPO_URI,
                                     g_param_spec_string ("repo-uri",
                                                          "repo uri",
                                                          "Map source tile repository uri",
                                                          OSM_REPO_URI,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

     g_object_class_install_property (object_class,
                                     PROP_PROXY_URI,
                                     g_param_spec_string ("proxy-uri",
                                                          "proxy uri",
                                                          "HTTP proxy uri or NULL",
                                                          NULL,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    /**
     * OsmGpsMap:user-agent:
     *
     * The default user-agent for downloading tiles from the #OsmGpsMap:map-source
     * is "libosmgpsmap/VERSION". The value of #OsmGpsMap:user-agent will be
     * appended to it.
     *
     * Since: 1.2.0
     **/
     g_object_class_install_property (object_class,
                                     PROP_USER_AGENT,
                                     g_param_spec_string ("user-agent",
                                                          "user agent",
                                                          "HTTP user agent or NULL",
                                                          NULL,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));
    /**
     * OsmGpsMap:tile-cache:
     *
     * Either a full path or one of the special format URIs
     * #OSM_GPS_MAP_CACHE_DISABLED, #OSM_GPS_MAP_CACHE_AUTO,
     * #OSM_GPS_MAP_CACHE_FRIENDLY. Also see #OsmGpsMap:tile-cache-base for a
     * full understanding.
     *
     * #OSM_GPS_MAP_CACHE_DISABLED disables the on disk tile cache (so all tiles
     * are fetched from the network. #OSM_GPS_MAP_CACHE_AUTO causes the tile
     * cache to be /tile-cache-base/md5(repo-uri), where md5 is the md5sum
     * of #OsmGpsMap:repo-uri. #OSM_GPS_MAP_CACHE_FRIENDLY
     * causes the tile cache to be /tile-cache-base/friendlyname(repo-uri).
     *
     * Any other string is interpreted as a local path, i.e. /path/to/cache
     **/
    g_object_class_install_property (object_class,
                                     PROP_TILE_CACHE_DIR,
                                     g_param_spec_string ("tile-cache",
                                                          "tile cache",
                                                          "Tile cache dir",
                                                          OSM_GPS_MAP_CACHE_AUTO,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    /**
     * OsmGpsMap:tile-cache-base:
     *
     * The base directory of the tile cache when you have constructed
     * the map with #OsmGpsMap:tile-cache set to #OSM_GPS_MAP_CACHE_AUTO or
     * #OSM_GPS_MAP_CACHE_FRIENDLY
     *
     * The string is interpreted as a local path, i.e. /path/to/cache. If NULL
     * is supplied, map tiles are cached starting in the users cache directory,
     * (as outlined in the
     * <ulink url="http://www.freedesktop.org/wiki/Specifications/basedir-spec">
     * <citetitle>XDG Base Directory Specification</citetitle></ulink>). To get the
     * base directory where map tiles will be cached call
     * osm_gps_map_get_default_cache_directory()
     *
     **/
    g_object_class_install_property (object_class,
                                     PROP_TILE_CACHE_BASE_DIR,
                                     g_param_spec_string ("tile-cache-base",
                                                          "tile cache-base",
                                                          "Base directory to which friendly and auto paths are appended",
                                                          NULL,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    /**
     * OsmGpsMap:tile-cache-expiry:
     *
     * Maximum age in seconds for on-disk cached tiles before they are
     * refreshed in the background. A value of 0 disables automatic refresh
     * (the default).
     *
     * When using OpenStreetMap's standard tile server
     * (tile.openstreetmap.org), non-zero values shorter than 7 days
     * (604800 seconds) are clamped to 7 days to comply with the OSMF
     * tile usage policy.
     *
     * Since: 1.3.0
     **/
    g_object_class_install_property (object_class,
                                     PROP_TILE_CACHE_EXPIRY,
                                     g_param_spec_uint ("tile-cache-expiry",
                                                        "tile cache expiry",
                                                        "On-disk tile cache expiry in seconds (0 disables)",
                                                        0,
                                                        G_MAXUINT,
                                                        0,
                                                        G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    /**
     * OsmGpsMap:zoom:
     *
     * The map zoom level. Connect to ::notify::zoom if you want to be informed
     * when this changes.
    **/
    g_object_class_install_property (object_class,
                                     PROP_ZOOM,
                                     g_param_spec_int ("zoom",
                                                       "zoom",
                                                       "Map zoom level",
                                                       MIN_ZOOM, /* minimum property value */
                                                       MAX_ZOOM, /* maximum property value */
                                                       3,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_TILE_ZOOM_OFFSET,
                                     g_param_spec_int ("tile-zoom-offset",
                                                       "tile zoom-offset",
                                                       "Number of zoom-levels to upsample tiles",
                                                       MIN_TILE_ZOOM_OFFSET, /* minimum propery value */
                                                       MAX_TILE_ZOOM_OFFSET, /* maximum propery value */
                                                       0,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_MAX_ZOOM,
                                     g_param_spec_int ("max-zoom",
                                                       "max zoom",
                                                       "Maximum zoom level",
                                                       MIN_ZOOM, /* minimum property value */
                                                       MAX_ZOOM, /* maximum property value */
                                                       OSM_MAX_ZOOM,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_MIN_ZOOM,
                                     g_param_spec_int ("min-zoom",
                                                       "min zoom",
                                                       "Minimum zoom level",
                                                       MIN_ZOOM, /* minimum property value */
                                                       MAX_ZOOM, /* maximum property value */
                                                       OSM_MIN_ZOOM,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_LATITUDE,
                                     g_param_spec_float ("latitude",
                                                         "latitude",
                                                         "Latitude in degrees",
                                                         -90.0, /* minimum property value */
                                                         90.0, /* maximum property value */
                                                         0,
                                                         G_PARAM_READABLE));

    g_object_class_install_property (object_class,
                                     PROP_LONGITUDE,
                                     g_param_spec_float ("longitude",
                                                         "longitude",
                                                         "Longitude in degrees",
                                                         -180.0, /* minimum property value */
                                                         180.0, /* maximum property value */
                                                         0,
                                                         G_PARAM_READABLE));

    g_object_class_install_property (object_class,
                                     PROP_MAP_X,
                                     g_param_spec_int ("map-x",
                                                       "map-x",
                                                       "Initial map x location",
                                                       G_MININT, /* minimum property value */
                                                       G_MAXINT, /* maximum property value */
                                                       890,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_MAP_Y,
                                     g_param_spec_int ("map-y",
                                                       "map-y",
                                                       "Initial map y location",
                                                       G_MININT, /* minimum property value */
                                                       G_MAXINT, /* maximum property value */
                                                       515,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    /**
     * OsmGpsMap:tiles-queued:
     *
     * The number of tiles currently waiting to download. Connect to
     * ::notify::tiles-queued if you want to be informed when this changes
    **/
    g_object_class_install_property (object_class,
                                     PROP_TILES_QUEUED,
                                     g_param_spec_int ("tiles-queued",
                                                       "tiles-queued",
                                                       "The number of tiles currently waiting to download",
                                                       G_MININT, /* minimum property value */
                                                       G_MAXINT, /* maximum property value */
                                                       0,
                                                       G_PARAM_READABLE));

    g_object_class_install_property (object_class,
                                     PROP_GPS_TRACK_WIDTH,
                                     g_param_spec_float ("gps-track-width",
                                                         "gps-track-width",
                                                         "The width of the lines drawn for the gps track",
                                                         0.0,       /* minimum property value */
                                                         100.0,     /* maximum property value */
                                                         4.0,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_GPS_POINT_R1,
                                     g_param_spec_int ("gps-track-point-radius",
                                                       "gps-track-point-radius",
                                                       "The radius of the gps point inner circle",
                                                       0,           /* minimum property value */
                                                       G_MAXINT,    /* maximum property value */
                                                       5,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_GPS_POINT_R2,
                                     g_param_spec_int ("gps-track-highlight-radius",
                                                       "gps-track-highlight-radius",
                                                       "The radius of the gps point highlight circle",
                                                       0,           /* minimum property value */
                                                       G_MAXINT,    /* maximum property value */
                                                       20,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    /**
     * OsmGpsMap:map-source:
     *
     * A #OsmGpsMapSource_t representing the tile repository to use
     *
     * <note>
     * <para>
     * If you do not wish to use the default map tiles (provided by OpenStreeMap)
     * it is recommened that you set this property at construction, instead
     * of setting #OsmGpsMap:repo-uri.
     * </para>
     * </note>
     **/
    g_object_class_install_property (object_class,
                                     PROP_MAP_SOURCE,
                                     g_param_spec_int ("map-source",
                                                       "map source",
                                                       "The map source ID",
                                                       0,          /* minimum property value */
                                                       G_MAXINT,    /* maximum property value */
                                                       0,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE));

    g_object_class_install_property (object_class,
                                     PROP_IMAGE_FORMAT,
                                     g_param_spec_string ("image-format",
                                                          "image format",
                                                          "The map source tile repository image format (jpg, png)",
                                                          OSM_IMAGE_FORMAT,
                                                          G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_DRAG_LIMIT,
                                     g_param_spec_int ("drag-limit",
                                                       "drag limit",
                                                       "The number of pixels the user has to move the pointer in order to start dragging",
                                                       0,           /* minimum property value */
                                                       G_MAXINT,    /* maximum property value */
                                                       10,
                                                       G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    /**
     * OsmGpsMap::changed:
     *
     * The #OsmGpsMap::changed signal is emitted any time the map zoom or map center
     * is chaged (such as by dragging or zooming).
     *
     * <note>
     * <para>
     * If you are only interested in the map zoom, then you can simply connect
     * to ::notify::zoom
     * </para>
     * </note>
     **/
    g_signal_new ("changed", OSM_TYPE_GPS_MAP,
                  G_SIGNAL_RUN_FIRST, 0, NULL, NULL,
                  g_cclosure_marshal_VOID__VOID, G_TYPE_NONE, 0);
}

/* C / truncates toward 0; tile index must floor like fill_tiles_pixel(). */
static inline int
floor_div_tile (int px)
{
    int tile = px / TILESIZE;

    if (px < 0 && (px % TILESIZE) != 0)
        tile--;

    return tile;
}

/**
 * osm_gps_map_download_maps:
 * @map: a #OsmGpsMap widget
 * @pt1: (in): north west corner
 * @pt2: (in): south east corner
 * @zoom_start: (in): start of zoom range
 * @zoom_end: (in): end of zoom range
 *
 * Downloads all tiles over the supplied zoom range in the rectangular
 * region specified by pt1 (north west corner) to pt2 (south east corner).
 * The corners are normalized to a rectangular longitude/latitude bounding
 * box without wrapping across the antimeridian.
 *
 * <warning>
 * <para>
 * This is a bulk prefetch and can queue a lot of work: at most 128 tiles
 * per axis per zoom. It stops queueing when MAX_DOWNLOAD_TILES (10000)
 * tiles are already pending. Do not call it on tile.openstreetmap.org
 * (%OSM_GPS_MAP_SOURCE_OPENSTREETMAP):
 * the OSMF tile usage policy forbids bulk downloading. Only prefetch from
 * sources whose operator allows it. Tiles are written only to the on-disk
 * cache, so a cache directory and a download source are required.
 * </para>
 * </warning>
 *
 **/
void
osm_gps_map_download_maps (OsmGpsMap *map, OsmGpsMapPoint *pt1, OsmGpsMapPoint *pt2, int zoom_start, int zoom_end)
{
    OsmGpsMapPrivate *priv = map->priv;
    const int max_axis_tiles = 128; /* #2 sanity limit per axis and zoom */
    float rlat1, rlon1, rlat2, rlon2;
    int zoom;

    if (priv->is_disposed || !pt1 || !pt2)
        return;

    if (!isfinite(pt1->rlat) || !isfinite(pt1->rlon) ||
        !isfinite(pt2->rlat) || !isfinite(pt2->rlon))
        return;

    /* keep float-to-int casts inside the projection's valid range */
    rlat1 = CLAMP(pt1->rlat, -MAX_LAT, MAX_LAT);
    rlon1 = CLAMP(pt1->rlon, -M_PI, M_PI);
    rlat2 = CLAMP(pt2->rlat, -MAX_LAT, MAX_LAT);
    rlon2 = CLAMP(pt2->rlon, -M_PI, M_PI);

    if (priv->cache_dir == NULL || priv->cache_dir[0] == '\0' ||
        g_strcmp0(priv->tile_dir, OSM_GPS_MAP_CACHE_DISABLED) == 0) {
        g_warning("download_maps needs an on-disk tile cache to keep prefetched tiles");
        return;
    }

    if (priv->repo_uri == NULL || g_strcmp0(priv->repo_uri, "none://") == 0) {
        g_warning("download_maps needs a tile source");
        return;
    }

    if (priv->min_zoom > priv->max_zoom) {
        g_warning("download_maps needs valid zoom limits");
        return;
    }

    zoom_end = CLAMP(zoom_end, priv->min_zoom, priv->max_zoom);
    zoom_start = CLAMP(zoom_start, priv->min_zoom, priv->max_zoom);
    if (zoom_start > zoom_end) {
        int tmp = zoom_start;
        zoom_start = zoom_end;
        zoom_end = tmp;
    }

    g_object_ref(map);

    for (zoom = zoom_start; zoom <= zoom_end; zoom++) {
        gchar *filename;
        int i, j, x1, y1, x2, y2, max_tile;
        int geo_x1, geo_y1, geo_x2, geo_y2;
        int num_tiles = 0;
        gint64 nx, ny;
        double tile_scale = (1 << zoom) / 2.0;

        x1 = floor_div_tile(lon2pixel(zoom, rlon1));
        y1 = floor_div_tile(lat2pixel(zoom, rlat1));
        x2 = floor_div_tile(lon2pixel(zoom, rlon2));
        y2 = floor_div_tile(lat2pixel(zoom, rlat2));

        /* corners may be supplied in either order */
        if (x1 > x2) {
            int tmp = x1;
            x1 = x2;
            x2 = tmp;
        }
        if (y1 > y2) {
            int tmp = y1;
            y1 = y2;
            y2 = tmp;
        }

        max_tile = (1 << zoom) - 1;
        geo_x1 = CLAMP((int)floor(tile_scale * (1.0 + MIN(rlon1, rlon2) / M_PI)), 0, max_tile);
        geo_x2 = CLAMP((int)floor(tile_scale * (1.0 + MAX(rlon1, rlon2) / M_PI)), 0, max_tile);
        geo_y1 = CLAMP((int)floor(tile_scale * (1.0 - atanh(sin(MAX(rlat1, rlat2))) / M_PI)), 0, max_tile);
        geo_y2 = CLAMP((int)floor(tile_scale * (1.0 - atanh(sin(MIN(rlat1, rlat2))) / M_PI)), 0, max_tile);
        x1 = MIN(x1, geo_x1);
        x2 = MAX(x2, geo_x2);
        y1 = MIN(y1, geo_y1);
        y2 = MAX(y2, geo_y2);

        /* +180 deg and the poles map one tile past the edge; clamp them in */
        x1 = CLAMP(x1, 0, max_tile);
        x2 = CLAMP(x2, 0, max_tile);
        y1 = CLAMP(y1, 0, max_tile);
        y2 = CLAMP(y2, 0, max_tile);

        /* inclusive counts; gint64 avoids overflow at high zoom */
        nx = (gint64)(x2 - x1 + 1);
        ny = (gint64)(y2 - y1 + 1);
        if (nx > max_axis_tiles || ny > max_axis_tiles ||
            nx * ny > MAX_DOWNLOAD_TILES) {
            g_warning("Aborting download of zoom level %d and up, because "
                      "number of tiles would exceed the prefetch limit", zoom);
            break;
        }

        /* loop x1-x2 */
        for(i=x1; i<=x2; i++) {
            /* loop y1 - y2 */
            for(j=y1; j<=y2; j++) {
                guint expiry = osm_gps_map_effective_tile_cache_expiry (map);
                gint64 now_sec = g_get_real_time () / G_USEC_PER_SEC;
                gboolean tile_exists = FALSE;
                /* x = i, y = j */
                filename = osm_gps_map_tile_filename (priv, zoom, i, j);
                if (osm_gps_map_tile_file_needs_download (filename, expiry, now_sec, &tile_exists)) {
                    /* live count catches handlers that queue on notify */
                    if (g_hash_table_size(priv->tile_queue) >= MAX_DOWNLOAD_TILES) {
                        g_warning("Aborting download because %d tiles are "
                                  "already queued", MAX_DOWNLOAD_TILES);
                        g_free(filename);
                        g_object_unref(map);
                        return;
                    }
                    osm_gps_map_download_tile_full(map, zoom, i, j, FALSE, TRUE, tile_exists);
                    num_tiles++;
                    if (priv->is_disposed ||
                        priv->cache_dir == NULL || priv->cache_dir[0] == '\0' ||
                        priv->repo_uri == NULL || g_strcmp0(priv->repo_uri, "none://") == 0) {
                        g_free(filename);
                        g_object_unref(map);
                        return;
                    }
                }
                g_free(filename);
            }
        }
        g_debug("DL @Z:%d = %d tiles", zoom, num_tiles);
    }
    g_object_unref(map);
}

static void
cancel_message (char *key, OsmTileQueueEntry *entry, void *userdata)
{
    /* an explicit cancel must not trigger the viewport redraw/retry logic */
    entry->stale_cancelled = FALSE;
    entry->requeue = FALSE;
    entry->explicit = FALSE;
    g_cancellable_cancel(entry->cancellable);
}

/**
 * osm_gps_map_download_cancel_all:
 * @map: a #OsmGpsMap widget
 *
 * Cancels all tiles currently being downloaded. Typically used if you wish to
 * cancel a large number of tiles queued using osm_gps_map_download_maps()
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_download_cancel_all (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;

    if (priv->tile_queue)
        g_hash_table_foreach (priv->tile_queue, (GHFunc)cancel_message, NULL);
}

/**
 * osm_gps_map_get_bbox:
 * @map: a #OsmGpsMap widget
 * @pt1: (out): point to be filled with the top left location
 * @pt2: (out): point to be filled with the bottom right location
 *
 * Returns the geographic locations of the bounding box describing the contents
 * of the current window, i.e the top left and bottom right corners.
 *
 * The viewport center is normalized into [-pi, pi] while keeping @pt1->rlon <= @pt2->rlon
 * so range-query consumers keep working after repeated horizontal panning.
 * When the viewport spans at least a full world width, @pt1->rlon is -pi and
 * @pt2->rlon is pi.
 **/
void
osm_gps_map_get_bbox (OsmGpsMap *map, OsmGpsMapPoint *pt1, OsmGpsMapPoint *pt2)
{
    GtkAllocation allocation;
    OsmGpsMapPrivate *priv = map->priv;

    if (pt1 && pt2) {
        gint64 world_px = world_width_px (priv->map_zoom);
        gint64 half_w, center_x, x1;

        gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);
        half_w = allocation.width / 2;
        center_x = (gint64)priv->map_x + half_w;
        if (center_x < 0 || center_x > world_px)
            center_x = wrap_mod_i64 (center_x, world_px);
        x1 = center_x - half_w;

        pt1->rlat = pixel2lat(priv->map_zoom, priv->map_y);
        pt2->rlat = pixel2lat(priv->map_zoom, priv->map_y + allocation.height);
        if (allocation.width >= world_px) {
            pt1->rlon = -M_PI;
            pt2->rlon = M_PI;
        } else {
            pt1->rlon = pixel2lon(priv->map_zoom, (int)x1);
            pt2->rlon = pixel2lon(priv->map_zoom, (int)(x1 + allocation.width));
        }
    }
}

/**
 * osm_gps_map_zoom_fit_bbox:
 * @map: a #OsmGpsMap widget
 * @latitude1: (in): latitude of 1st point in degrees
 * @latitude2: (in): latitude of 2nd point in degrees
 * @longitude1: (in): longtitude of 1st point in degrees
 * @longitude2: (in): longtitude of 2nd point in degrees
 *
 * Zoom and center the map so that both points fit inside the window.
 *
 * Since: 1.1.0
 **/
void
osm_gps_map_zoom_fit_bbox (OsmGpsMap *map, float latitude1, float latitude2, float longitude1, float longitude2)
{
    GtkAllocation allocation;
    int zoom;
    gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
    zoom = latlon2zoom (allocation.height, allocation.width, deg2rad(latitude1), deg2rad(latitude2), deg2rad(longitude1), deg2rad(longitude2));
    osm_gps_map_set_center_and_zoom (map, (latitude1 + latitude2) / 2, (longitude1 + longitude2) / 2, zoom);
}

/**
 * osm_gps_map_set_center_and_zoom:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @zoom: desired zoom level
 *
 * Set map center and desired zoom level
 *
 * Since: 0.7.0
 **/
void osm_gps_map_set_center_and_zoom (OsmGpsMap *map, float latitude, float longitude, int zoom)
{
    osm_gps_map_set_center (map, latitude, longitude);
    osm_gps_map_set_zoom (map, zoom);
}

/**
 * osm_gps_map_set_center:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 *
 * Set map center, does not change zoom level
 *
 **/
void
osm_gps_map_set_center (OsmGpsMap *map, float latitude, float longitude)
{
    int pixel_x, pixel_y;
    OsmGpsMapPrivate *priv;
    GtkAllocation allocation;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));

    priv = map->priv;
    gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);
    g_object_set(G_OBJECT(map), "auto-center", FALSE, NULL);

    priv->center_rlat = deg2rad(latitude);
    priv->center_rlon = wrap_rlon(deg2rad(longitude));

    pixel_x = lon2pixel(priv->map_zoom, priv->center_rlon);
    pixel_y = lat2pixel(priv->map_zoom, priv->center_rlat);

    priv->map_x = pixel_x - allocation.width/2;
    priv->map_y = pixel_y - allocation.height/2;

    osm_gps_map_map_redraw_idle(map);

    g_signal_emit_by_name(map, "changed");
}

/**
 * osm_gps_map_set_zoom_offset:
 * @map: a #OsmGpsMap widget
 * @zoom_offset: tile zoom offset
 *
 * Set tile zoom offset
 *
 **/
void
osm_gps_map_set_zoom_offset (OsmGpsMap *map, int zoom_offset)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP(map));
    priv = map->priv;

    if (zoom_offset != priv->tile_zoom_offset)
    {
        priv->tile_zoom_offset = zoom_offset;
        osm_gps_map_map_redraw_idle (map);
    }
}

/**
 * osm_gps_map_set_zoom:
 * @map: a #OsmGpsMap widget
 * @zoom: (in): Desired zoom level
 *
 * Set map zoom to the desired zoom level
 *
 * Returns: zoom level
 *
 **/
int
osm_gps_map_set_zoom (OsmGpsMap *map, int zoom)
{
    int width_center, height_center;
    OsmGpsMapPrivate *priv;
    GtkAllocation allocation;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), 0);
    priv = map->priv;

    if (zoom != priv->map_zoom)
    {
        gtk_widget_get_allocation(GTK_WIDGET(map), &allocation);
        width_center  = allocation.width / 2;
        height_center = allocation.height / 2;

        /* update zoom but constrain [min_zoom..max_zoom] */
        priv->map_zoom = CLAMP(zoom, priv->min_zoom, priv->max_zoom);
        priv->map_x = lon2pixel(priv->map_zoom, priv->center_rlon) - width_center;
        priv->map_y = lat2pixel(priv->map_zoom, priv->center_rlat) - height_center;

        osm_gps_map_map_redraw_idle(map);

        g_signal_emit_by_name(map, "changed");
        g_object_notify(G_OBJECT(map), "zoom");
    }
    return priv->map_zoom;
}

/**
 * osm_gps_map_zoom_in:
 * @map: a #OsmGpsMap widget
  *
 * Zoom in by 1 step
 *
 * Returns: zoom level
 *
 **/
int
osm_gps_map_zoom_in (OsmGpsMap *map)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), 0);
    return osm_gps_map_set_zoom(map, map->priv->map_zoom+1);
}

/**
 * osm_gps_map_zoom_out:
 * @map: a #OsmGpsMap widget
 *
 * Zoom out by 1 step
 *
 * Returns: zoom level
 *
 **/
int
osm_gps_map_zoom_out (OsmGpsMap *map)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), 0);
    return osm_gps_map_set_zoom(map, map->priv->map_zoom-1);
}

/**
 * osm_gps_map_new:
 *
 * Returns a new #OsmGpsMap object, defaults to showing data from
 * <ulink url="http://www.openstreetmap.org"><citetitle>OpenStreetMap</citetitle></ulink>
 *
 * See the properties description for more information about construction
 * parameters than could be passed to g_object_new()
 *
 * Returns: (transfer full): a newly created #OsmGpsMap object.
 **/
GtkWidget *
osm_gps_map_new (void)
{
    return g_object_new (OSM_TYPE_GPS_MAP, NULL);
}

/**
 * osm_gps_map_scroll:
 * @map: a #OsmGpsMap widget
 * @dx: pixels to scroll in NS (positive: scroll nort, negative: scroll south)
 * @dy: pixels to scroll in EW (positive: scroll east, negative: scroll west)
 *
 * Scrolls the map by @dx, @dy pixels (positive north, east)
 *
 **/
void
osm_gps_map_scroll (OsmGpsMap *map, gint dx, gint dy)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;

    priv->map_x = osm_gps_map_bound_map_x (priv, (gint64)priv->map_x + dx);
    priv->map_y += dy;
    center_coord_update(map);

    osm_gps_map_map_redraw_idle (map);
}

/**
 * osm_gps_map_get_scale:
 * @map: a #OsmGpsMap widget
 *
 * Get the scale of the map at the center, in meters/pixel.
 *
 * Returns: the scale of the map at the center, in meters/pixel.
 *
 **/
float
osm_gps_map_get_scale (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), OSM_GPS_MAP_INVALID);
    priv = map->priv;

    return osm_gps_map_get_scale_at_point(priv->map_zoom, priv->center_rlat, priv->center_rlon);
}

/**
 * osm_gps_map_get_default_cache_directory:
 *
 * Returns (transfer full): the default cache directory for the library, that is the base
 * directory to which the full cache path is appended. If
 * #OsmGpsMap:tile-cache-base is omitted from the constructor then this value
 * is used.
 *
 **/
gchar *
osm_gps_map_get_default_cache_directory (void)
{
    return g_build_filename(
                        g_get_user_cache_dir(),
                        "osmgpsmap",
                        NULL);
}

/**
 * osm_gps_map_set_keyboard_shortcut:
 * @map: a #OsmGpsMap widget
 * @key: a #OsmGpsMapKey_t
 * @keyval: a keyval to bind
 *
 * Associates a keyboard shortcut with the supplied @keyval
 * (as returned by #gdk_keyval_from_name or simiar). The action given in @key
 * will be triggered when the corresponding @keyval is pressed. By default
 * no keyboard shortcuts are associated.
 *
 **/
void
osm_gps_map_set_keyboard_shortcut (OsmGpsMap *map, OsmGpsMapKey_t key, guint keyval)
{
    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    g_return_if_fail(key < OSM_GPS_MAP_KEY_MAX);

    map->priv->keybindings[key] = keyval;
    map->priv->keybindings_enabled = TRUE;
}

/**
 * osm_gps_map_track_add:
 * @map: a #OsmGpsMap widget
 * @track: a @OsmGpsMapTrack object
 *
 * Add a track to map
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_track_add (OsmGpsMap *map, OsmGpsMapTrack *track)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;
    if (priv->is_disposed)
        return;

    g_object_ref(track);
    connect_track_signals (track, map);
    queue_index_add (&priv->tracks, &priv->track_links, track);
    osm_gps_map_map_redraw_idle(map);
}

/**
 * osm_gps_map_track_remove_all:
 * @map: a #OsmGpsMap widget
 *
 * Remove all tracks
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_track_remove_all (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;
    GList *removed;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;

    g_object_ref (map);
    removed = priv->tracks.head;
    g_queue_init (&priv->tracks);
    queue_index_clear (&priv->track_links);
    for (GList *l = removed; l != NULL; l = l->next) {
        if (!map_references_track (priv, l->data)) {
            cancel_point_drag (priv, l->data);
            disconnect_track_signals (l->data, map);
        }
    }
    g_list_free_full (removed, g_object_unref);
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
}

/**
 * osm_gps_map_track_remove:
 * @map: a #OsmGpsMap widget
 * @track: a #OsmGpsMapTrack object
 *
 * Remove given track from map
 *
 * Since: 0.7.0
 **/
gboolean
osm_gps_map_track_remove (OsmGpsMap *map, OsmGpsMapTrack *track)
{
    OsmGpsMapPrivate *priv;
    gboolean found;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), FALSE);
    g_return_val_if_fail (track != NULL, FALSE);
    priv = map->priv;

    g_object_ref (map);
    found = queue_index_remove (&priv->tracks, &priv->track_links, track, NULL);
    if (found) {
        if (!map_references_track (priv, track)) {
            cancel_point_drag (priv, track);
            disconnect_track_signals (track, map);
        }
        g_object_unref (track);
    }
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
    return found;
}

void
osm_gps_map_polygon_add (OsmGpsMap *map, OsmGpsMapPolygon *poly)
{
    OsmGpsMapPrivate *priv;
    OsmGpsMapTrack *track;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;
    if (priv->is_disposed)
        return;

    g_object_ref(poly);
    track = osm_gps_map_polygon_get_track (poly);
    if (!queue_index_contains (&priv->poly_links, poly)) {
        g_signal_connect (poly, "notify", G_CALLBACK (on_polygon_changed), map);
        _osm_gps_map_polygon_add_map (poly, map);
    }
    connect_track_signals (track, map);
    poly_track_count_add (priv, track, 1);
    queue_index_add (&priv->polygons, &priv->poly_links, poly);
    osm_gps_map_map_redraw_idle(map);
}

void
osm_gps_map_polygon_remove_all(OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;
    GList *removed;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;

    g_object_ref (map);
    removed = priv->polygons.head;
    g_queue_init (&priv->polygons);
    queue_index_clear (&priv->poly_links);
    if (priv->poly_track_counts)
        g_hash_table_remove_all (priv->poly_track_counts);
    for (GList *l = removed; l != NULL; l = l->next) {
        OsmGpsMapTrack *track = osm_gps_map_polygon_get_track (l->data);
        _osm_gps_map_polygon_remove_map (l->data, map);
        g_signal_handlers_disconnect_by_func (l->data, G_CALLBACK (on_polygon_changed), map);
        if (track && !map_references_track (priv, track)) {
            cancel_point_drag (priv, track);
            disconnect_track_signals (track, map);
        }
    }
    g_list_free_full (removed, g_object_unref);
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
}

gboolean
osm_gps_map_polygon_remove(OsmGpsMap *map, OsmGpsMapPolygon *poly)
{
    OsmGpsMapPrivate *priv;
    gboolean found, still_present = FALSE;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), FALSE);
    g_return_val_if_fail (poly != NULL, FALSE);
    priv = map->priv;

    g_object_ref (map);
    found = queue_index_remove (&priv->polygons, &priv->poly_links, poly, &still_present);
    if (found) {
        OsmGpsMapTrack *track = osm_gps_map_polygon_get_track (poly);
        poly_track_count_add (priv, track, -1);
        if (!still_present) {
            _osm_gps_map_polygon_remove_map (poly, map);
            g_signal_handlers_disconnect_by_func (poly, G_CALLBACK (on_polygon_changed), map);
            if (!map_references_track (priv, track)) {
                cancel_point_drag (priv, track);
                disconnect_track_signals (track, map);
            }
        }
        g_object_unref (poly);
    }
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
    return found;
}


/**
 * osm_gps_map_gps_clear:
 * @map: a #OsmGpsMap widget
 *
 * Clear GPS track history
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_gps_clear (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;
    OsmGpsMapTrack *old_track;
    gfloat width;
    gboolean width_changed = FALSE;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;
    if (priv->is_disposed)
        return;

    g_object_ref (map);
    old_track = priv->gps_track;
    width = priv->gps_track_width;
    if (old_track) {
        g_object_get (old_track, "line-width", &width, NULL);
        width_changed = (width != priv->gps_track_width);
    }
    priv->gps_track_width = width;
    priv->gps_track = g_object_new (OSM_TYPE_GPS_MAP_TRACK,
                                    "line-width", width,
                                    NULL);
    connect_track_signals (priv->gps_track, map);
    if (old_track) {
        if (!map_references_track (priv, old_track)) {
            cancel_point_drag (priv, old_track);
            disconnect_track_signals (old_track, map);
        }
        g_object_unref (old_track);
    }
    if (width_changed && !priv->is_disposed)
        g_object_notify (G_OBJECT (map), "gps-track-width");
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle (map);
    g_object_unref (map);
}

/**
 * osm_gps_map_gps_get_track:
 * @map: a #OsmGpsMap widget
 *
 * Get internal GPS track history
 *
 * Returns: (transfer none): The #OsmGpsMapTrack of the internal GPS track,
 * i.e. that which is modified when calling osm_gps_map_gps_add(). You must
 * not free this.
 * Since: 0.7.0
 **/
OsmGpsMapTrack *
osm_gps_map_gps_get_track (OsmGpsMap *map)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), NULL);
    return map->priv->gps_track;
}

/**
 * osm_gps_map_gps_add:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @heading: GPS degrees or #OSM_GPS_MAP_INVALID to disable showing heading
 *
 * Set current GPS point to given lat/lon point with given heading.
 * If record-trip-history is set, add point to trip history
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_gps_add (OsmGpsMap *map, float latitude, float longitude, float heading)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;

    /* update the current point */
    priv->gps->rlat = deg2rad(latitude);
    priv->gps->rlon = deg2rad(longitude);
    priv->gps_track_used = TRUE;
    priv->gps_heading = deg2rad(heading);

    /* If trip marker add to list of gps points */
    if (priv->trip_history_record_enabled) {
        OsmGpsMapPoint point = { 0 };
        osm_gps_map_point_set_degrees (&point, latitude, longitude);
        /* this will cause a redraw to be scheduled */
        osm_gps_map_track_add_point (priv->gps_track, &point);
    } else {
        osm_gps_map_map_redraw_idle (map);
        maybe_autocenter_map (map);
    }
}

/**
 * osm_gps_map_image_add:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @image: (in): Image pixbuf
 *
 * Creates @OsmGpsMapImage with given params and adds it to map images
 *
 * Returns: (transfer full): A #OsmGpsMapImage representing the added pixbuf
 * Since: 0.7.0
 **/
OsmGpsMapImage *
osm_gps_map_image_add (OsmGpsMap *map, float latitude, float longitude, GdkPixbuf *image)
{
    return osm_gps_map_image_add_with_alignment_z (map, latitude, longitude, image, 0.5, 0.5, 0);
}

/**
 * osm_gps_map_image_add_z:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @image: (in): Image pixbuf
 * @zorder: z-order of image
 *
 * Creates @OsmGpsMapImage with given params and adds it to map images
 *
 * Returns: (transfer full): A #OsmGpsMapImage representing the added pixbuf
 * Since: 0.7.4
 **/
OsmGpsMapImage *
osm_gps_map_image_add_z (OsmGpsMap *map, float latitude, float longitude, GdkPixbuf *image, gint zorder)
{
    return osm_gps_map_image_add_with_alignment_z (map, latitude, longitude, image, 0.5, 0.5, zorder);
}

static void
on_image_changed (OsmGpsMapImage *image, GParamSpec *pspec, OsmGpsMap *map)
{
    if (!pspec || g_strcmp0 (pspec->name, "z-order") == 0)
        map->priv->images_dirty = TRUE;
    osm_gps_map_map_redraw_idle (map);
}

static void
osm_gps_map_clear_images (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv = map->priv;
    GList *head = priv->images.head;
    GList *l;

    g_queue_init (&priv->images);
    queue_index_clear (&priv->image_links);
    priv->images_dirty = FALSE;

    for (l = head; l != NULL; l = l->next) {
        g_signal_handlers_disconnect_by_func (l->data,
                                              G_CALLBACK (on_image_changed),
                                              map);
        g_object_unref (l->data);
    }
    g_list_free (head);
}

/**
 * osm_gps_map_image_add_with_alignment:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @image: (in): Image pixbuf
 * @xalign: x-align of image
 * @yalign: y-align of image
 *
 * Creates @OsmGpsMapImage with given params and adds it to map images
 *
 * Returns: (transfer full): A #OsmGpsMapImage representing the added pixbuf
 * Since: 0.7.0
 **/
OsmGpsMapImage *
osm_gps_map_image_add_with_alignment (OsmGpsMap *map, float latitude, float longitude, GdkPixbuf *image, float xalign, float yalign)
{
    return osm_gps_map_image_add_with_alignment_z (map, latitude, longitude, image, xalign, yalign, 0);
}

static gint
osm_gps_map_image_z_compare (gconstpointer item1,
                             gconstpointer item2,
                             gpointer      user_data)
{
    gint z1 = osm_gps_map_image_get_zorder (OSM_GPS_MAP_IMAGE (item1));
    gint z2 = osm_gps_map_image_get_zorder (OSM_GPS_MAP_IMAGE (item2));

    if (z1 < z2)
        return -1;
    if (z1 > z2)
        return 1;
    return 0;
}

/**
 * osm_gps_map_image_add_with_alignment_z:
 * @map: a #OsmGpsMap widget
 * @latitude: latitude in degrees
 * @longitude: longitude in degrees
 * @image: (in): Image pixbuf
 * @xalign: x-align of image
 * @yalign: y-align of image
 * @zorder: z-order of image
 *
 * Creates @OsmGpsMapImage with given params and adds it to map images
 *
 * Returns: (transfer full): A #OsmGpsMapImage representing the added pixbuf
 * Since: 0.7.4
 **/
OsmGpsMapImage *
osm_gps_map_image_add_with_alignment_z (OsmGpsMap *map, float latitude, float longitude, GdkPixbuf *image, float xalign, float yalign, gint zorder)
{
    OsmGpsMapPrivate *priv;
    OsmGpsMapImage *im;
    OsmGpsMapPoint pt = { 0 };

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), NULL);
    priv = map->priv;
    pt.rlat = deg2rad(latitude);
    pt.rlon = deg2rad(longitude);

    im = g_object_new (OSM_TYPE_GPS_MAP_IMAGE, "pixbuf", image, "x-align", xalign, "y-align", yalign, "point", &pt, "z-order", zorder, NULL);
    if (!priv->is_disposed) {
        /* Explicit disconnect on remove/clear/dispose avoids O(n^2) GLib weak-ref teardown on map. */
        g_signal_connect (im, "notify",
                          G_CALLBACK (on_image_changed), map);

        if (!priv->images_dirty && priv->images.tail != NULL) {
            gint tail_z = osm_gps_map_image_get_zorder (OSM_GPS_MAP_IMAGE (priv->images.tail->data));
            if (osm_gps_map_image_get_zorder (im) < tail_z)
                priv->images_dirty = TRUE;
        }
        queue_index_add (&priv->images, &priv->image_links, im);
        osm_gps_map_map_redraw_idle (map);

        g_object_ref (im);
    }
    return im;
}

/**
 * osm_gps_map_image_remove:
 * @map: a #OsmGpsMap widget
 * @image: (in): a @OsmGpsMapImage to remove
 *
 * Remove image from list of images
 *
 * Returns: true if image was on list of images
 *
 * Since: 0.7.0
 **/
gboolean
osm_gps_map_image_remove (OsmGpsMap *map, OsmGpsMapImage *image)
{
    OsmGpsMapPrivate *priv;
    gboolean found;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), FALSE);
    g_return_val_if_fail (image != NULL, FALSE);

    priv = map->priv;
    g_object_ref (map);
    found = queue_index_remove (&priv->images, &priv->image_links, image, NULL);
    if (found) {
        g_signal_handlers_disconnect_by_func (image,
                                              G_CALLBACK (on_image_changed),
                                              map);
        g_object_unref (image);
    }
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
    return found;
}

/**
 * osm_gps_map_image_remove_all:
 * @map: a #OsmGpsMap widget
 *
 * Remove all images from map
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_image_remove_all (OsmGpsMap *map)
{
    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));

    g_object_ref (map);
    osm_gps_map_clear_images (map);
    if (!map->priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
}

/**
 * osm_gps_map_layer_add:
 * @map: a #OsmGpsMap widget
 * @layer: a #OsmGpsMapLayer object
 *
 * Add layer to map
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_layer_add (OsmGpsMap *map, OsmGpsMapLayer *layer)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    g_return_if_fail (OSM_GPS_MAP_IS_LAYER (layer));
    priv = map->priv;
    if (priv->is_disposed)
        return;

    g_object_ref(G_OBJECT(layer));
    queue_index_add (&priv->layers, &priv->layer_links, layer);
    priv->layers_add_gen++;
}

/**
 * osm_gps_map_layer_remove:
 * @map: a #OsmGpsMap widget
 * @layer: a #OsmGpsMapLayer object
 *
 * Remove layer from map
 *
 * Returns: whether layer was found and removed
 * Since: 0.7.0
 **/
gboolean
osm_gps_map_layer_remove (OsmGpsMap *map, OsmGpsMapLayer *layer)
{
    OsmGpsMapPrivate *priv;
    gboolean found;

    g_return_val_if_fail (OSM_GPS_MAP_IS_MAP (map), FALSE);
    g_return_val_if_fail (layer != NULL, FALSE);
    priv = map->priv;

    g_object_ref (map);
    found = queue_index_remove (&priv->layers, &priv->layer_links, layer, NULL);
    if (found)
        g_object_unref (layer);
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
    return found;
}

/**
 * osm_gps_map_layer_remove_all:
 * @map: a #OsmGpsMap widget
 *
 * Remove all layers from map
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_layer_remove_all (OsmGpsMap *map)
{
    OsmGpsMapPrivate *priv;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    priv = map->priv;

    g_object_ref (map);
    queue_index_clear (&priv->layer_links);
    queue_clear_gobjects (&priv->layers);
    if (!priv->is_disposed)
        osm_gps_map_map_redraw_idle(map);
    g_object_unref (map);
}

/**
 * osm_gps_map_convert_screen_to_geographic:
 * @map: a #OsmGpsMap widget
 * @pixel_x: pixel location on map, x axis
 * @pixel_y: pixel location on map, y axis
 * @pt: (out): location
 *
 * Convert the given pixel location on the map into corresponding
 * location on the globe
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_convert_screen_to_geographic(OsmGpsMap *map, gint pixel_x, gint pixel_y, OsmGpsMapPoint *pt)
{
    OsmGpsMapPrivate *priv;
    int map_x0, map_y0;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    g_return_if_fail (pt);

    priv = map->priv;
    map_x0 = priv->map_x - EXTRA_BORDER;
    map_y0 = priv->map_y - EXTRA_BORDER;

    pt->rlat = pixel2lat(priv->map_zoom, map_y0 + pixel_y);
    pt->rlon = pixel2lon_wrapped(priv->map_zoom, (gint64)map_x0 + pixel_x);
}

/**
 * osm_gps_map_convert_geographic_to_screen:
 * @map: a #OsmGpsMap widget
 * @pt: location
 * @pixel_x: (out): pixel location on map, x axis
 * @pixel_y: (out): pixel location on map, y axis
 *
 * Convert the given location on the globe to the corresponding
 * pixel locations on the map.
 *
 * Since: 0.7.0
 **/
void
osm_gps_map_convert_geographic_to_screen(OsmGpsMap *map, OsmGpsMapPoint *pt, gint *pixel_x, gint *pixel_y)
{
    OsmGpsMapPrivate *priv;
    int map_x0, map_y0;

    g_return_if_fail (OSM_GPS_MAP_IS_MAP (map));
    g_return_if_fail (pt);

    priv = map->priv;
    map_x0 = priv->map_x - EXTRA_BORDER;
    map_y0 = priv->map_y - EXTRA_BORDER;

    if (pixel_x) {
        GtkAllocation allocation;
        gint64 world_px = world_width_px (priv->map_zoom);
        gint64 x = (gint64)lon2pixel(priv->map_zoom, pt->rlon) - map_x0 + priv->drag_mouse_dx;
        gtk_widget_get_allocation (GTK_WIDGET (map), &allocation);
        gint64 center_x = allocation.width / 2;
        *pixel_x = (gint)(center_x + wrap_dx_i64 (x - center_x, world_px));
    }
    if (pixel_y)
        *pixel_y = lat2pixel(priv->map_zoom, pt->rlat) - map_y0 + priv->drag_mouse_dy;
}

/**
 * osm_gps_map_get_event_location:
 * @map: a #OsmGpsMap widget
 * @event: A #GtkEventButton that occured on the map
 *
 * A convenience function for getting the geographic location of events,
 * such as mouse clicks, on the map
 *
 * Free returned point with g_free
 *
 * Returns: (transfer full): The point on the globe corresponding to the click
 * Since: 0.7.0
 **/
OsmGpsMapPoint *
osm_gps_map_get_event_location (OsmGpsMap *map, GdkEventButton *event)
{
    OsmGpsMapPoint *p = osm_gps_map_point_new_degrees(0.0,0.0);
    osm_gps_map_convert_screen_to_geographic(map, event->x, event->y, p);
    return p;
}
