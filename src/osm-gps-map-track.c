/* -*- Mode: C; indent-tabs-mode: nil; c-basic-offset: 4; tab-width: 4 -*- */
/* vim:set et sw=4 ts=4 */
/*
 * Copyright (C) 2013 John Stowers <john.stowers@gmail.com>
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
 * SECTION:osm-gps-map-track
 * @short_description: A list of GPS points
 * @stability: Stable
 * @include: osm-gps-map.h
 *
 * #OsmGpsMapTrack stores multiple #OsmGpsMapPoint objects, i.e. a track, and
 * describes how such a track should be drawn on the map
 * (see osm_gps_map_track_add()), including its colour, width, etc.
 **/

#include <gdk/gdk.h>
#include <math.h>
#include <string.h>

#include "converter.h"
#include "osm-gps-map-track.h"

enum
{
    PROP_0,
    PROP_VISIBLE,
    PROP_TRACK,
    PROP_LINE_WIDTH,
    PROP_ALPHA,
    PROP_COLOR,
    PROP_EDITABLE,
    PROP_CLICKABLE,
    PROP_HIGHLIGHT_POINT,
    PROP_HIGHLIGHT_COLOR
};

enum
{
    POINT_ADDED,
    POINT_CHANGED,
    POINT_INSERTED,
    POINT_REMOVED,
    POINT_CLICKED,
    LAST_SIGNAL
};

static guint signals[LAST_SIGNAL] = {0,};

struct _OsmGpsMapTrackPrivate
{
    GSList *track;
    GSList **nodes;
    guint n_nodes;
    guint nodes_head;
    guint nodes_cap;
    gboolean visible;
    gfloat linewidth;
    gfloat alpha;
    GdkRGBA color;
    gboolean editable;
    gboolean clickable;

    /*
     * Properties for highlighted points.
     * highlight_point - Must be a pointer to a element in the list of points
     * associated with this track or NULL.
     * highlight_color - The color used to indicate this point as highlighted.
     */
    OsmGpsMapPoint *highlight_point;
    GdkRGBA highlight_color;
};

G_DEFINE_TYPE_WITH_PRIVATE(OsmGpsMapTrack, osm_gps_map_track, G_TYPE_OBJECT)

#define DEFAULT_R   (0.6)
#define DEFAULT_G   (0)
#define DEFAULT_B   (0)
#define DEFAULT_A   (0.6)

#define DEFAULT_HIGHLIGHT_R   (0)
#define DEFAULT_HIGHLIGHT_G   (0)
#define DEFAULT_HIGHLIGHT_B   (0.6)
#define DEFAULT_HIGHLIGHT_A   (0.6)

static void
track_nodes_grow (OsmGpsMapTrackPrivate *priv)
{
    guint new_cap;
    GSList **new_nodes;

    if (priv->nodes_cap > G_MAXUINT / 2)
        g_error ("OsmGpsMapTrack point count overflow");
    new_cap = priv->nodes_cap ? (priv->nodes_cap * 2) : 16;
    new_nodes = g_new (GSList *, new_cap);
    if (priv->n_nodes > 0) {
        guint first = MIN (priv->n_nodes, priv->nodes_cap - priv->nodes_head);
        memcpy (new_nodes, priv->nodes + priv->nodes_head, first * sizeof (GSList *));
        if (first < priv->n_nodes)
            memcpy (new_nodes + first, priv->nodes, (priv->n_nodes - first) * sizeof (GSList *));
    }
    g_free (priv->nodes);
    priv->nodes = new_nodes;
    priv->nodes_head = 0;
    priv->nodes_cap = new_cap;
}

static OsmGpsMapPoint *
osm_gps_map_track_resolve_point (OsmGpsMapTrackPrivate *priv,
                                 OsmGpsMapPoint *point)
{
    GSList *l;

    if (!point)
        return NULL;
    if (g_slist_find (priv->track, point) != NULL)
        return point;
    /* GI bindings copy GBoxed return values from get_point(); match by value
     * so priv->highlight_point always references the owned list element. */
    for (l = priv->track; l != NULL; l = l->next) {
        OsmGpsMapPoint *p = l->data;
        if (p->rlat == point->rlat && p->rlon == point->rlon)
            return p;
    }
    return NULL;
}

static void
osm_gps_map_track_get_property (GObject    *object,
                                guint       property_id,
                                GValue     *value,
                                GParamSpec *pspec)
{
    OsmGpsMapTrackPrivate *priv = OSM_GPS_MAP_TRACK(object)->priv;

    switch (property_id)
    {
        case PROP_VISIBLE:
            g_value_set_boolean(value, priv->visible);
            break;
        case PROP_TRACK:
            g_value_set_pointer(value, priv->track);
            break;
        case PROP_LINE_WIDTH:
            g_value_set_float(value, priv->linewidth);
            break;
        case PROP_ALPHA:
            g_value_set_float(value, priv->alpha);
            break;
        case PROP_COLOR:
            g_value_set_boxed(value, &priv->color);
            break;
        case PROP_EDITABLE:
            g_value_set_boolean(value, priv->editable);
            break;
        case PROP_CLICKABLE:
            g_value_set_boolean(value, priv->clickable);
            break;
        case PROP_HIGHLIGHT_POINT:
            g_value_set_boxed(value, priv->highlight_point);
            break;
        case PROP_HIGHLIGHT_COLOR:
            g_value_set_boxed(value, &priv->highlight_color);
            break;
        default:
            G_OBJECT_WARN_INVALID_PROPERTY_ID (object, property_id, pspec);
    }
}

static void
osm_gps_map_track_set_property (GObject      *object,
                                guint         property_id,
                                const GValue *value,
                                GParamSpec   *pspec)
{
    OsmGpsMapTrackPrivate *priv = OSM_GPS_MAP_TRACK(object)->priv;

    switch (property_id)
    {
        case PROP_VISIBLE:
            priv->visible = g_value_get_boolean (value);
            break;
        case PROP_TRACK:
            priv->track = g_value_get_pointer (value);
            priv->n_nodes = 0;
            priv->nodes_head = 0;
            for (GSList *l = priv->track; l != NULL; l = l->next) {
                if (priv->n_nodes == priv->nodes_cap)
                    track_nodes_grow (priv);
                priv->nodes[priv->n_nodes++] = l;
            }
            break;
        case PROP_LINE_WIDTH:
            priv->linewidth = g_value_get_float (value);
            break;
        case PROP_ALPHA:
            priv->alpha = g_value_get_float (value);
            break;
        case PROP_COLOR: {
            GdkRGBA *c = g_value_get_boxed (value);
            priv->color.red = c->red;
            priv->color.green = c->green;
            priv->color.blue = c->blue;
            } break;
        case PROP_EDITABLE:
            priv->editable = g_value_get_boolean(value);
            break;
        case PROP_CLICKABLE:
            priv->clickable = g_value_get_boolean(value);
            break;
        case PROP_HIGHLIGHT_POINT: {
            OsmGpsMapPoint *pt = g_value_get_boxed(value);
            OsmGpsMapPoint *resolved = osm_gps_map_track_resolve_point (priv, pt);
            g_return_if_fail (pt == NULL || resolved != NULL);
            priv->highlight_point = resolved;
            } break;
        case PROP_HIGHLIGHT_COLOR: {
            GdkRGBA *c = g_value_get_boxed (value);
            if (c)
                priv->highlight_color = *c;
            } break;
        default:
            G_OBJECT_WARN_INVALID_PROPERTY_ID (object, property_id, pspec);
    }
}

static void
osm_gps_map_track_dispose (GObject *object)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (object));
    OsmGpsMapTrackPrivate *priv = OSM_GPS_MAP_TRACK(object)->priv;

    if (priv->track) {
        priv->highlight_point = NULL;
        g_slist_free_full (priv->track, g_free);
        priv->track = NULL;
    }
    priv->n_nodes = 0;
    priv->nodes_head = 0;

    G_OBJECT_CLASS (osm_gps_map_track_parent_class)->dispose (object);
}

static void
osm_gps_map_track_finalize (GObject *object)
{
    g_clear_pointer (&OSM_GPS_MAP_TRACK(object)->priv->nodes, g_free);
    G_OBJECT_CLASS (osm_gps_map_track_parent_class)->finalize (object);
}

static void
osm_gps_map_track_class_init (OsmGpsMapTrackClass *klass)
{
    GObjectClass *object_class = G_OBJECT_CLASS (klass);

    object_class->get_property = osm_gps_map_track_get_property;
    object_class->set_property = osm_gps_map_track_set_property;
    object_class->dispose = osm_gps_map_track_dispose;
    object_class->finalize = osm_gps_map_track_finalize;

    g_object_class_install_property (object_class,
                                     PROP_VISIBLE,
                                     g_param_spec_boolean ("visible",
                                                           "visible",
                                                           "should this track be visible",
                                                           TRUE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_TRACK,
                                     g_param_spec_pointer ("track",
                                                           "track",
                                                           "list of points for the track",
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT_ONLY));

    g_object_class_install_property (object_class,
                                     PROP_LINE_WIDTH,
                                     g_param_spec_float ("line-width",
                                                         "line-width",
                                                         "width of the lines drawn for the track",
                                                         0.0,       /* minimum property value */
                                                         100.0,     /* maximum property value */
                                                         4.0,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_ALPHA,
                                     g_param_spec_float ("alpha",
                                                         "alpha",
                                                         "alpha transparency of the track",
                                                         0.0,       /* minimum property value */
                                                         1.0,       /* maximum property value */
                                                         DEFAULT_A,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_COLOR,
                                     g_param_spec_boxed ("color",
                                                         "color",
                                                         "color of the track",
                                                         GDK_TYPE_RGBA,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE));

    g_object_class_install_property (object_class,
                                     PROP_EDITABLE,
                                     g_param_spec_boolean ("editable",
                                                           "editable",
                                                           "should this track be editable",
                                                           FALSE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_CLICKABLE,
                                     g_param_spec_boolean ("clickable",
                                                           "clickable",
                                                           "should this track be clickable",
                                                           FALSE,
                                                           G_PARAM_READABLE | G_PARAM_WRITABLE | G_PARAM_CONSTRUCT));

    g_object_class_install_property (object_class,
                                     PROP_HIGHLIGHT_POINT,
                                     g_param_spec_boxed ("highlight-point",
                                                         "highlight point",
                                                         "point in this track that must be highlighted",
                                                         OSM_TYPE_GPS_MAP_POINT,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE));

    g_object_class_install_property (object_class,
                                     PROP_HIGHLIGHT_COLOR,
                                     g_param_spec_boxed ("highlight-color",
                                                         "highlight color",
                                                         "color used to mark a highlighted point",
                                                         GDK_TYPE_RGBA,
                                                         G_PARAM_READABLE | G_PARAM_WRITABLE));

    /**
    * OsmGpsMapTrack::point-added:
    * @self: A #OsmGpsMapTrack
    * @arg1: The added #OsmGpsMapPoint
    *
    * The #OsmGpsMapTrack::point-added signal is emitted whenever a #OsmGpsMapPoint
    * is added to the #OsmGpsMapTrack.
    */
	signals [POINT_ADDED] = g_signal_new ("point-added",
	                            OSM_TYPE_GPS_MAP_TRACK,
	                            G_SIGNAL_RUN_FIRST,
	                            0,
	                            NULL,
	                            NULL,
	                            g_cclosure_marshal_VOID__BOXED,
	                            G_TYPE_NONE,
	                            1,
                                OSM_TYPE_GPS_MAP_POINT);

    signals [POINT_CHANGED] = g_signal_new ("point-changed",
	                            OSM_TYPE_GPS_MAP_TRACK,
	                            G_SIGNAL_RUN_FIRST,
	                            0,
	                            NULL,
	                            NULL,
	                            g_cclosure_marshal_VOID__INT,
	                            G_TYPE_NONE,
	                            1,
	                            G_TYPE_INT);

    signals [POINT_INSERTED] = g_signal_new ("point-inserted",
	                            OSM_TYPE_GPS_MAP_TRACK,
	                            G_SIGNAL_RUN_FIRST,
	                            0,
	                            NULL,
	                            NULL,
	                            g_cclosure_marshal_VOID__INT,
	                            G_TYPE_NONE,
	                            1,
	                            G_TYPE_INT);

    signals [POINT_REMOVED] = g_signal_new ("point-removed",
	                            OSM_TYPE_GPS_MAP_TRACK,
	                            G_SIGNAL_RUN_FIRST,
	                            0,
	                            NULL,
	                            NULL,
	                            g_cclosure_marshal_VOID__INT,
	                            G_TYPE_NONE,
	                            1,
	                            G_TYPE_INT);

    /**
     * OsmGpsMapTrack::point-clicked:
     * @self: A #OsmGpsMapTrack
     * @point: The clicked #OsmGpsMapPoint
     *
     * Emitted when a point on a clickable #OsmGpsMapTrack (or clickable
     * #OsmGpsMapPolygon) is clicked.
     *
     * Since: 1.3.0
     */
    signals [POINT_CLICKED] = g_signal_new ("point-clicked",
	                            OSM_TYPE_GPS_MAP_TRACK,
	                            G_SIGNAL_RUN_FIRST,
	                            0,
	                            NULL,
	                            NULL,
	                            g_cclosure_marshal_VOID__BOXED,
	                            G_TYPE_NONE,
	                            1,
	                            OSM_TYPE_GPS_MAP_POINT);
}

static void
osm_gps_map_track_init (OsmGpsMapTrack *self)
{
    self->priv = osm_gps_map_track_get_instance_private(self);

    self->priv->color.red = DEFAULT_R;
    self->priv->color.green = DEFAULT_G;
    self->priv->color.blue = DEFAULT_B;

    self->priv->highlight_color.red = DEFAULT_HIGHLIGHT_R;
    self->priv->highlight_color.green = DEFAULT_HIGHLIGHT_G;
    self->priv->highlight_color.blue = DEFAULT_HIGHLIGHT_B;
    self->priv->highlight_color.alpha = DEFAULT_HIGHLIGHT_A;

    self->priv->highlight_point = NULL;
}

static void
track_insert_node (OsmGpsMapTrackPrivate *priv, OsmGpsMapPoint *p, int pos)
{
    GSList *node = g_slist_prepend (NULL, p);
    guint idx = (pos < 0 || (guint)pos > priv->n_nodes) ? priv->n_nodes : (guint)pos;
    guint mask;

    if (priv->n_nodes == priv->nodes_cap)
        track_nodes_grow (priv);
    mask = priv->nodes_cap - 1;

    if (idx > 0) {
        GSList *prev = priv->nodes[(priv->nodes_head + idx - 1) & mask];
        node->next = prev->next;
        prev->next = node;
    } else {
        node->next = priv->track;
        priv->track = node;
    }

    if (idx == 0) {
        priv->nodes_head = (priv->nodes_head - 1) & mask;
        priv->nodes[priv->nodes_head] = node;
    } else if (idx == priv->n_nodes) {
        priv->nodes[(priv->nodes_head + priv->n_nodes) & mask] = node;
    } else if (idx <= priv->n_nodes / 2) {
        priv->nodes_head = (priv->nodes_head - 1) & mask;
        for (guint i = 0; i < idx; i++)
            priv->nodes[(priv->nodes_head + i) & mask] = priv->nodes[(priv->nodes_head + i + 1) & mask];
        priv->nodes[(priv->nodes_head + idx) & mask] = node;
    } else {
        for (guint i = priv->n_nodes; i > idx; i--)
            priv->nodes[(priv->nodes_head + i) & mask] = priv->nodes[(priv->nodes_head + i - 1) & mask];
        priv->nodes[(priv->nodes_head + idx) & mask] = node;
    }
    priv->n_nodes++;
}

void
osm_gps_map_track_add_point (OsmGpsMapTrack *track, const OsmGpsMapPoint *point)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    g_return_if_fail (point != NULL);

    OsmGpsMapPoint *p = g_boxed_copy (OSM_TYPE_GPS_MAP_POINT, point);
    track_insert_node (track->priv, p, -1);
    g_signal_emit (track, signals[POINT_ADDED], 0, p);
}

void
osm_gps_map_track_remove_point(OsmGpsMapTrack* track, int pos)
{
    OsmGpsMapTrackPrivate *priv;
    GSList *link;
    OsmGpsMapPoint *pgl;
    guint idx, mask;

    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    priv = track->priv;
    if (pos < 0 || (guint)pos >= priv->n_nodes)
        return;

    idx = (guint)pos;
    mask = priv->nodes_cap - 1;
    link = priv->nodes[(priv->nodes_head + idx) & mask];
    pgl = link->data;
    if (idx > 0)
        priv->nodes[(priv->nodes_head + idx - 1) & mask]->next = link->next;
    else
        priv->track = link->next;
    g_slist_free_1 (link);

    if (idx == 0) {
        priv->nodes_head = (priv->nodes_head + 1) & mask;
    } else if (idx == priv->n_nodes - 1) {
        /* tail pop: only n_nodes decrements */
    } else if (idx < priv->n_nodes / 2) {
        for (guint i = idx; i > 0; i--)
            priv->nodes[(priv->nodes_head + i) & mask] = priv->nodes[(priv->nodes_head + i - 1) & mask];
        priv->nodes_head = (priv->nodes_head + 1) & mask;
    } else {
        for (guint i = idx; i + 1 < priv->n_nodes; i++)
            priv->nodes[(priv->nodes_head + i) & mask] = priv->nodes[(priv->nodes_head + i + 1) & mask];
    }
    priv->n_nodes--;
    if (priv->n_nodes == 0)
        priv->nodes_head = 0;

    if (priv->highlight_point == pgl) {
        priv->highlight_point = NULL;
        g_object_notify (G_OBJECT (track), "highlight-point");
    }
    g_signal_emit (track, signals[POINT_REMOVED], 0, pos);
    g_boxed_free (OSM_TYPE_GPS_MAP_POINT, pgl);
}

int osm_gps_map_track_n_points(OsmGpsMapTrack* track)
{
    return (int)track->priv->n_nodes;
}

void
osm_gps_map_track_insert_point (OsmGpsMapTrack* track, const OsmGpsMapPoint* np, int pos)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    g_return_if_fail (np != NULL);

    OsmGpsMapPoint *p = g_boxed_copy (OSM_TYPE_GPS_MAP_POINT, np);
    track_insert_node (track->priv, p, pos);
    g_signal_emit (track, signals[POINT_INSERTED], 0, pos);
}

OsmGpsMapPoint* osm_gps_map_track_get_point(OsmGpsMapTrack* track, int pos)
{
    OsmGpsMapTrackPrivate* priv = track->priv;
    if (pos < 0 || (guint)pos >= priv->n_nodes)
        return NULL;
    return priv->nodes[(priv->nodes_head + (guint)pos) & (priv->nodes_cap - 1)]->data;
}


GSList *
osm_gps_map_track_get_points (OsmGpsMapTrack *track)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_TRACK (track), NULL);
    return track->priv->track;
}

void
osm_gps_map_track_set_color (OsmGpsMapTrack *track, GdkRGBA *color)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    track->priv->color.red = color->red;
    track->priv->color.green = color->green;
    track->priv->color.blue = color->blue;
}

void
osm_gps_map_track_get_color (OsmGpsMapTrack *track, GdkRGBA *color)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    color->red = track->priv->color.red;
    color->green = track->priv->color.green;
    color->blue = track->priv->color.blue;
}

void
osm_gps_map_track_set_highlight_color (OsmGpsMapTrack *track, GdkRGBA *color)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    g_return_if_fail (color != NULL);
    track->priv->highlight_color = *color;
    g_object_notify (G_OBJECT (track), "highlight-color");
}

void
osm_gps_map_track_get_highlight_color (OsmGpsMapTrack *track, GdkRGBA *color)
{
    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    g_return_if_fail (color != NULL);
    *color = track->priv->highlight_color;
}

double
osm_gps_map_track_get_length(OsmGpsMapTrack* track)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_TRACK (track), 0.0);

    GSList* points = track->priv->track;
    double ret = 0.0;
    OsmGpsMapPoint* point_a = NULL;
    OsmGpsMapPoint* point_b = NULL;

    while(points)
    {
        point_a = point_b;
        point_b = points->data;
        if(point_a)
        {
            double dlat = (double)point_b->rlat - (double)point_a->rlat;
            double dlon = (double)point_b->rlon - (double)point_a->rlon;
            double sin_dlat = sin (dlat * 0.5);
            double sin_dlon = sin (dlon * 0.5);
            double h = sin_dlat * sin_dlat +
                       cos ((double)point_a->rlat) * cos ((double)point_b->rlat) *
                       sin_dlon * sin_dlon;
            h = CLAMP (h, 0.0, 1.0);
            ret += 2.0 * atan2 (sqrt (h), sqrt (1.0 - h)) * 6371109.0; //the mean radius of earth
        }
        points = points->next;
    }
    return ret;
}

void
osm_gps_map_track_set_highlight_point(OsmGpsMapTrack* track, OsmGpsMapPoint *point)
{
    OsmGpsMapPoint *resolved;

    g_return_if_fail (OSM_GPS_MAP_IS_TRACK (track));
    resolved = osm_gps_map_track_resolve_point (track->priv, point);
    g_return_if_fail (point == NULL || resolved != NULL);
    track->priv->highlight_point = resolved;
    /* Notify ourself of the new highlight point.
     * When a map object is listening it will update the map. */
    g_object_notify (G_OBJECT (track), "highlight-point");
}

OsmGpsMapPoint *
osm_gps_map_track_get_highlight_point(OsmGpsMapTrack* track)
{
    g_return_val_if_fail (OSM_GPS_MAP_IS_TRACK (track), NULL);
    return track->priv->highlight_point;
}


OsmGpsMapTrack *
osm_gps_map_track_new (void)
{
    return g_object_new (OSM_TYPE_GPS_MAP_TRACK, NULL);
}

