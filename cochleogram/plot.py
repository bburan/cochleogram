from matplotlib import patches as mpatches
from matplotlib import path as mpath
from matplotlib import pyplot as plt
from matplotlib import patheffects as path_effects
from matplotlib import transforms
import numpy as np

from cochleogram.config import CELLS, CELL_COLORS
from cochleogram.util import make_plot_path


def _plot_piece(ax, piece, xo, yo, xmax, ymax, freq_map=None, freq_spiral=None,
                cells=None, channels=None, label_piece=False,
                label_position='bottom'):
    tile = piece.merge_tiles()
    img = tile.get_image(channels=channels)
    extent = tile.get_image_extent()
    xr = extent[0] - xo
    yr = extent[2] - yo
    xe = extent[1] - extent[0]
    ye = extent[3] - extent[2]
    extent = (xo, xo+xe, yo, yo+ye)
    t = tile.get_image_transform() + ax.transData
    ax.imshow(img.swapaxes(0, 1), origin='lower', extent=extent, transform=t)

    if freq_spiral is not None:
        subset = freq_spiral.query('piece == @piece.piece')
        x = subset['x_orig']
        y = subset['y_orig']
        l, = ax.plot(x-xr, y-yr, 'k-', lw=1)
        l.set_path_effects([
            path_effects.Stroke(linewidth=2, foreground='white'),
            path_effects.Normal(),
        ])
        ax.plot(x.iloc[0]-xr, y.iloc[0]-yr, 'yo', ms=4)
        t = ax.annotate('HF', (x.iloc[0]-xr, y.iloc[0]-yr), (-15, -15),
                        color='yellow', textcoords='offset points')
        t.set_path_effects([
            path_effects.Stroke(linewidth=3, foreground='black'),
            path_effects.Normal(),
        ])

    if freq_map is not None:
        for freq, freq_df in freq_map.items():
            if freq_df['piece'] != piece.piece:
                continue
            x = freq_df['x_orig']
            y = freq_df['y_orig']
            f = f'{freq:.1f}'
            ax.plot(x-xr, y-yr, 'ko', mec='w', mew=2)
            t = ax.annotate(f, (x-xr, y-yr), (5, 5), color='white',
                            textcoords='offset points')
            t.set_path_effects([
                path_effects.Stroke(linewidth=3, foreground='black'),
                path_effects.Normal(),
            ])

    if cells is not None:
        for cell in cells:
            x, y = piece.cells[cell].get_nodes()
            x = np.subtract(x, xr)
            y = np.subtract(y, yr)
            ax.plot(x, y, 'w.')

    if label_piece:
        label = f'Piece {piece.piece}'
        if piece.region is not None:
            label = f'{label} ({piece.region})'
        if piece.copied_from:
            label = f'{label} from {piece.copied_from}'

        x = xo + xe / 2
        if label_position == 'bottom':
            y = yo
            va = 'top'
        else:
            y = yo + ye
            va = 'bottom'

        t = ax.text(x, y, label, color='black', ha='center', va=va)
        t.set_path_effects([
            path_effects.Stroke(linewidth=3, foreground='white'),
            path_effects.Normal(),
        ])

    xo += xe
    ymax = max(ymax, yo+ye)
    xmax = max(xmax, xo)
    return xo, yo, xmax, ymax


def plot_piece(ax, piece):
    _plot_piece(ax, piece, 0, 0, 0, 0)


def plot_composite(cochlea, freq_map=None, cells=None, channels=None,
                   label_pieces=True, freq_spiral=False, species=None):
    figure, ax = plt.subplots(1, 1, figsize=(11, 8.5))

    if freq_map is not None and species is not None:
        freq_map = cochlea.make_frequency_map(species=species, **freq_map)
    if freq_spiral and species is not None:
        freq_spiral = cochlea.calculate_distance(species=species)
    else:
        freq_spiral = None

    xo, yo = 0, 0
    xmax, ymax = 0, 0
    for piece in cochlea.pieces[:3]:
        xo, yo, xmax, ymax = _plot_piece(ax, piece, xo, yo, xmax, ymax,
                                         freq_map, freq_spiral, cells,
                                         channels, label_piece=label_pieces,
                                         label_position='bottom')
    xo, yo = 0, ymax
    for piece in cochlea.pieces[3:]:
        xo, yo, xmax, ymax = _plot_piece(ax, piece, xo, yo, xmax, ymax,
                                         freq_map, freq_spiral, cells,
                                         channels, label_piece=label_pieces,
                                         label_position='top')
    ax.set_facecolor('k')
    ax.axis([0, xmax, 0, ymax])
    ax.set_xticks([])
    ax.set_yticks([])

    figure.subplots_adjust(left=0.025, right=0.975, top=0.9, bottom=0.025)
    return figure


def plot_slide_layout(cochlea):
    figure, ax = plt.subplots(1, 1)
    for piece in cochlea.pieces:
        for tile in piece.tiles:
            plot_tile(ax, tile)
    e = cochlea.get_rotated_extent()
    ax.axis(e)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_facecolor('k')
    return figure


def plot_tile(ax, tile, **kwargs):
    ax.imshow(tile.get_image().swapaxes(0, 1),
              origin='lower',
              aspect='equal',
              transform=tile.get_image_transform() + ax.transData,
              extent=tile.get_image_extent(),
              **kwargs)


def _plot_cell_count_panel(ax, piece, channels=None):
    '''
    Draw the max-projected image of a piece (or ROI tile) with each row's
    spiral, marked cells and excluded segments. The image is drawn with its
    lower left corner at the origin. Returns the width and height of the image
    in microns.
    '''
    tile = piece.merge_tiles()
    img = tile.get_image(channels=channels)
    extent = tile.get_image_extent()
    xr, yr = extent[0], extent[2]
    xe = extent[1] - extent[0]
    ye = extent[3] - extent[2]
    t = tile.get_image_transform() + ax.transData
    ax.imshow(img.swapaxes(0, 1), origin='lower', extent=(0, xe, 0, ye),
              transform=t)

    for cell in CELLS:
        color = CELL_COLORS[cell]
        spiral = piece.spirals[cell]

        xi, yi = spiral.interpolate()
        if len(xi) > 0:
            ax.plot(np.subtract(xi, xr), np.subtract(yi, yr), '-',
                    color=color, lw=1.5, zorder=5)

        if spiral.exclude:
            exc_path = make_plot_path(spiral, spiral.exclude)
            verts = exc_path.vertices - [xr, yr]
            if len(verts):
                patch = mpatches.PathPatch(
                    mpath.Path(verts, exc_path.codes),
                    facecolor='salmon', alpha=0.4, zorder=6, edgecolor='none')
                ax.add_patch(patch)

        cx, cy = piece.cells[cell].get_nodes()
        if len(cx):
            ax.plot(np.subtract(cx, xr), np.subtract(cy, yr), '.',
                    color=color, ms=3, zorder=7)

    return xe, ye


def _plot_cell_count_grid(items, labels, channels=None, figsize=(11, 8.5)):
    '''
    Lay out pieces (or ROI tiles) in a grid with one panel per item. All panels
    share the same scale so that pieces can be compared to each other. Each
    panel is titled with its label, and rows marked as unratable are listed
    below the panel.
    '''
    n = len(items)
    if n == 0:
        raise ValueError('Nothing to plot')
    # Choose the number of columns so that the grid roughly matches the aspect
    # ratio of the page.
    ncols = min(n, int(np.ceil(np.sqrt(n * figsize[0] / figsize[1]))))
    nrows = int(np.ceil(n / ncols))
    figure, axes = plt.subplots(nrows, ncols, figsize=figsize,
                                layout='constrained', squeeze=False)
    axes = axes.ravel()

    sizes = []
    for ax, item, label in zip(axes, items, labels):
        sizes.append(_plot_cell_count_panel(ax, item, channels))
        ax.set_title(label, fontsize=8)
        for i, (cell, reason) in enumerate(sorted(item.unratable.items())):
            ax.annotate(f'{cell}: {reason}', xy=(0.5, 0),
                        xycoords='axes fraction',
                        xytext=(0, -4 - i * 9), textcoords='offset points',
                        ha='center', va='top', fontsize=6,
                        color=CELL_COLORS[cell], annotation_clip=False)

    # Use the same span for every panel so that all are drawn to scale.
    width = max(s[0] for s in sizes)
    height = max(s[1] for s in sizes)
    for ax, (xe, ye) in zip(axes, sizes):
        x_pad = (width - xe) / 2
        y_pad = (height - ye) / 2
        ax.axis([-x_pad, xe + x_pad, -y_pad, ye + y_pad])
        ax.set_aspect('equal')
        ax.set_facecolor('k')
        ax.set_xticks([])
        ax.set_yticks([])
    for ax in axes[n:]:
        ax.set_visible(False)

    handles = [mpatches.Patch(color=CELL_COLORS[c], label=c) for c in CELLS]
    handles.append(mpatches.Patch(facecolor='salmon', alpha=0.4,
                                  label='Excluded'))
    figure.legend(handles=handles, loc='outside lower center', fontsize=7,
                  ncol=len(handles), frameon=False)
    return figure


def _piece_label(piece):
    label = f'Piece {piece.piece}'
    if piece.region is not None:
        label = f'{label} ({piece.region})'
    return label


def _tile_label(tile):
    if tile.frequency is not None:
        return f'{tile.frequency:.1f} kHz'
    return tile.name


def plot_cell_counts(cochlea, channels=None):
    '''
    Generate a figure showing every piece of a cochlea with its spirals, marked
    cells and excluded segments. Rows marked as unratable are listed below the
    piece.
    '''
    labels = [_piece_label(p) for p in cochlea.pieces]
    return _plot_cell_count_grid(cochlea.pieces, labels, channels)


def plot_tile_counts(collection, channels=None):
    '''
    Generate a figure showing every tile in a ROI (high magnification) dataset
    with its spirals, marked cells and excluded segments. Rows marked as
    unratable are listed below the tile.
    '''
    labels = [_tile_label(t) for t in collection.tiles]
    return _plot_cell_count_grid(collection.tiles, labels, channels)
