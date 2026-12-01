import logging as log

from importlib.metadata import version
import json
import re
from pathlib import Path
import pickle
import subprocess

from matplotlib import path as mpath
import numpy as np
import pandas as pd
from scipy import ndimage, optimize, signal

from ndimage_enaml.util import expand_path


def get_region(spline, start, end):
    x1, y1 = start
    x2, y2 = end
    xi, yi = spline.interpolate(resolution=0.001)
    i1 = argnearest(x1, y1, xi, yi)
    i2 = argnearest(x2, y2, xi, yi)
    ilb = min(i1, i2)
    iub = max(i1, i2)
    xs, ys = xi[ilb:iub], yi[ilb:iub]
    return xs, ys


def make_plot_path(spline, regions, path_width=15):
    if len(regions) == 0:
        verts = np.zeros((0, 2))
        return mpath.Path(verts, [])

    path_data = []
    for s, e in regions:
        xs, ys = get_region(spline, s, e)
        xe, ye = expand_path(xs, ys, 15)
        xlb, xub = xe[0, :], xe[-1, :]
        ylb, yub = ye[0, :], ye[-1, :]
        xc = np.r_[xlb[1:], xub[::-1]]
        yc = np.r_[ylb[1:], yub[::-1]]
        path_data.append((mpath.Path.MOVETO, [xlb[0], ylb[0]]))
        for x, y in zip(xc, yc):
            path_data.append((mpath.Path.LINETO, (x, y)))
        path_data.append((mpath.Path.CLOSEPOLY, [xlb[0], ylb[0]]))
    codes, verts = zip(*path_data)
    return mpath.Path(verts, codes)


def argnearest(x, y, xa, ya):
    xd = np.array(xa) - x
    yd = np.array(ya) - y
    d = np.sqrt(xd ** 2 + yd ** 2)
    return np.argmin(d)


def find_nuclei(x, y, i, spacing=5, prominence=None):
    xy_delta = np.median(np.sqrt(np.diff(x) ** 2 + np.diff(y) ** 2))
    distance = np.floor(spacing / xy_delta)
    p, _ = signal.find_peaks(i, distance=distance, prominence=prominence)
    return x[p], y[p]


def find_centroid(x, y, image, rx, ry, factor=4):
    x_center, y_center = [], []
    x = np.asarray(x)
    y = np.asarray(y)

    for xi, yi in zip(x, y):
        ylb, yub = int(round(yi-ry)), int(round(yi+ry))
        xlb, xub = int(round(xi-rx)), int(round(xi+rx))
        i = image[xlb:xub, ylb:yub].astype('int64')
        xc, yc = ndimage.center_of_mass(i ** factor)
        if np.isnan(xc) or np.isnan(yc):
            # If there are zero division errors (e.g., the entire ROI is zero),
            # then center_of_mass returns NaN.
            x_center.append(0)
            y_center.append(0)
        else:
            x_center.append(xc - rx)
            y_center.append(yc - ry)

    x_center = x + np.array(x_center)
    y_center = y + np.array(y_center)
    return x_center, y_center


def shortest_path(x, y, i=0):
    """
    Simple algorithm that assumes that the next "nearest" node is the one we
    want to draw a path through. This avoids trying to solve the complete
    traveling salesman problem.
    """
    # TODO: just use method in model
    nodes = list(zip(x, y))
    path = []
    while len(nodes) > 1:
        n = nodes.pop(i)
        path.append(n)
        d = np.sqrt(np.sum((np.array(nodes) - n) ** 2, axis=1))
        i = np.argmin(d)
    path.extend(nodes)
    return list(zip(*path))


def list_lif_stacks(filename):
    from readlif.reader import LifFile
    fh = LifFile(filename)
    return [stack.name for stack in fh.get_iter_image()]


def load_lif(filename, piece, max_xy=4096, dtype='uint8'):
    filename = Path(filename)

    from readlif.reader import LifFile
    from readlif.utilities import get_xml
    fh = LifFile(filename)
    for stack in fh.get_iter_image():
        if stack.name == piece:
            break
    else:
        raise ValueError(f'{piece} not found in {filename}')

    root, _ = get_xml(filename)
    node = root.find(f'.//Element[@Name="{piece}"]')

    # If the stage was not initialized, then X and Y position will be missing.
    try:
        y_pos = float(node.find('.//FilterSettingRecord[@Attribute="XPos"]').attrib['Variant'])
    except AttributeError:
        y_pos = 0
    try:
        x_pos = float(node.find('.//FilterSettingRecord[@Attribute="YPos"]').attrib['Variant'])
    except AttributeError:
        x_pos = 0

    # If we are just imaging the XY dimension this will not be set. I'm not
    # sure yet how we can distinguish a XYZ image with a single Z-slice from a XY
    # image.
    try:
        # This seems to work for the Z-axis.
        z_pos = float(node.find('.//DimensionDescription[@DimID="3"]').attrib['Origin'])
    except AttributeError:
        z_pos = 0


    rot = float(node.find('.//FilterSettingRecord[@Attribute="Scan Rotation"]').attrib['Variant'])
    rot_dir = float(node.find('.//FilterSettingRecord[@Attribute="Rotation Direction"]').attrib['Variant'])
    if rot_dir != 1:
        raise ValueError('Rotation direction is unexpected')

    system_number = node.find('.//FilterSettingRecord[@Attribute="System_Number"]').attrib['Variant']
    system_type = node.find('.//ScannerSettingRecord[@Identifier="SystemType"]').attrib['Variant']
    system = f'{system_type} {system_number}'

    pixels = np.array(stack.dims[:3])
    if stack.scale[2] is None:
        scale = list(stack.scale[:2]) + [1]
    else:
        scale = stack.scale[:3]

    voxel_size = 1 / np.array(scale)
    lower = np.array([x_pos, y_pos, z_pos]) * 1e6

    zoom = min(1, max_xy / max(pixels[:2]))
    voxel_size[:2] /= zoom

    nx = min(max_xy, pixels[0])
    ny = min(max_xy, pixels[1])

    shape = [ny, nx, stack.dims[2], stack.channels]
    img = np.empty(shape, dtype=np.float32)
    for c in range(stack.channels):
        for z, s in enumerate(stack.get_iter_z(c=c)):
            if zoom != 1:
                img[:, :, z, c] = ndimage.zoom(s, (zoom, zoom))
            else:
                img[:, :, z, c] = s

    # Z-step was negative. Flip stack to fix this so that we always have a
    # positive Z-step.
    if voxel_size[2] < 0:
        img = img[:, :, ::-1]
        voxel_size[2] = -voxel_size[2]

    channels = []
    for c in filename.stem.split('-')[2:]:
        if c in ('63x', '20x', '10x', 'CellCount'):
            continue
        channels.append({'name': c})

    # If the number of channels does not match what's in the filename, mark them as unknown.
    if len(channels) != img.shape[-1]:
        channels = [{'name': f'Unknown {c+1}'} for c in range(img.shape[-1])]

    # Note that all units should be in microns since this is the most logical
    # unit for a confocal analysis.
    info = {
        # XYZ voxel size in microns (um).
        'voxel_size': voxel_size.tolist(),
        # XYZ origin in microns (um).
        'lower': lower.tolist(),
        # Store version number of cochleogram along with the data (in case we
        # need to recover this later to figure out bugs).
        'version': version('cochleogram'),
        # Reader used to read in data
        'reader': 'lif',
        # System used. I am including this information just in case we have to
        # implement specific tweaks for each confocal system we use.
        'system': system,
        'note': 'XY position from stage coords seem to be swapped',
        'channels': channels,
        'rotation': rot,
    }

    # Rescale to range 0 ... 1
    img = img / img.max(axis=(0, 1, 2), keepdims=True)
    if 'int' in dtype:
        img *= 255

    # Coerce to dtype, reorder so that tile origin is in lower corner of image
    # (makes it easer to reconcile with plotting), and swap axes from YX to XY.
    # Final axes ordering should be XYZC where C is channel and origin of XY
    # should be in lower corner of screen.
    img = img.astype(dtype)[::-1].swapaxes(0, 1)

    return info, img


def channels_from_filename(filename, expected):
    # This assumes that the names in the filename are ordered by emission value
    # (e.g., low to high).
    channels = []
    exclude = ('63x', '20x', '10x', 'CellCount', 'WF')
    order = [c for c in filename.stem.split('_')[0].split('-')[2:] if c not in exclude]
    if len(order) != expected:
        file_name = ', '.join(order)
        file_info = ', '.join(c[1] for c in channel_config)
        raise ValueError(f'Mismatch between channels in filename and file ({file_name} != {file_info})')
    for i, c in enumerate(order):
        channels.append({
            'name': c,
            'display_color': channel_config[i][2],
            'emission': channel_config[i][3],
        })
    return channels


def ims_extract_str(attrs, key):
    return str(''.join(attrs[key].astype('U')))


def ims_extract_value(attrs, key):
    return float(''.join(attrs[key].astype('U')))


def float_rgb_to_hex(r, g, b):
    """Converts 0.0-1.0 RGB values to an HTML hex code."""
    # Multiply by 255, round to nearest whole number, and convert to integer
    r_int = int(round(r * 255))
    g_int = int(round(g * 255))
    b_int = int(round(b * 255))
    # Format as a hex string with leading zeros if necessary
    # {:02x} means: format as minimum 2 characters, lowercase hex
    return f"#{r_int:02x}{g_int:02x}{b_int:02x}".upper()


def ims_get_channel_config(fh):
    channel_config = []
    channel_index = 0
    for name, obj in fh['DataSetInfo'].items():
        if not name.startswith('Channel'):
            continue
        color = ims_extract_str(obj.attrs, 'Color')
        color = tuple(float(c) for c in color.split(' '))
        color = float_rgb_to_hex(*color)
        emission = ims_extract_str(obj.attrs, 'LSMEmissionWavelength')
        emission = int(emission.split(' ')[0])
        channel_config.append((channel_index, name, color, emission))
        channel_index += 1
    channel_config.sort(key=lambda x: x[-1])
    return channel_config


def ims_image_info(fh):
    image_attrs = fh['DataSetInfo/Image'].attrs
    xlb = ims_extract_value(image_attrs, 'ExtMin0')
    ylb = ims_extract_value(image_attrs, 'ExtMin1')
    zlb = ims_extract_value(image_attrs, 'ExtMin2')
    xub = ims_extract_value(image_attrs, 'ExtMax0')
    yub = ims_extract_value(image_attrs, 'ExtMax1')
    zub = ims_extract_value(image_attrs, 'ExtMax2')
    xvoxels = ims_extract_value(image_attrs, 'X')
    yvoxels = ims_extract_value(image_attrs, 'Y')
    zvoxels = ims_extract_value(image_attrs, 'Z')
    return {
        'lower': [xlb, ylb, zlb],
        'n_voxels': [
            int(xvoxels),
            int(yvoxels),
            int(zvoxels),
        ],
        'voxel_size': [
            np.abs(xub-xlb) / xvoxels,
            np.abs(yub-ylb) / yvoxels,
            np.abs(zub-zlb) / zvoxels,
        ],
        'channel_config': ims_get_channel_config(fh),
    }


def ims_image(fh, image_info):
    data = []
    for channel_node in fh['DataSet/ResolutionLevel 0/TimePoint 0'].values():
        data.append(channel_node['Data'][:][..., np.newaxis])
    data = np.concatenate(data, axis=-1)

    # Figure out sort order of channels to go from lowest to highest
    # emission wavelength.
    emission = []
    for i in range(data.shape[-1]):
        c_attrs = fh[f'DataSetInfo/Channel {i}'].attrs
        e = ims_extract_str(c_attrs, 'LSMEmissionWavelength')
        if '-' in e:
            e = float(e.split('-')[0])
        elif 'nm' in e:
            e = float(e.split(' ')[0])
        else:
            e = float(e)
        emission.append(e)
    i = np.argsort(emission)
    x, y, z = image_info['n_voxels']
    return data[:z, :y, :x, i].swapaxes(0, 2)


def load_ims(filename):
    import h5py
    fh = h5py.File(filename, 'r')
    info = ims_image_info(fh)
    img = ims_image(fh, info)
    info['channels'] = channels_from_filename(filename, info['channel_config'])
    return info, img


def czi_get_channel_config_confocal(fh):
    # This is the old approach to loading the channel config
    channel_config = []
    channel_index = 0
    for track in fh.meta.findall('.//Track[@IsActivated="true"]'):
        for channel in track.findall('.//Channel[@IsActivated="true"]'):
            color = channel.find('Color').text
            # Color appears to be in ARGB format. Drop the A since Matplotlib
            # prefers RGBA and we don't really deal with alpha values yet.
            color = f'#{color[3:]}'
            name = channel.find('FluorescenceDye/ShortName').text
            emission = int(channel.find('AdditionalDyeInformation/DyeMaxEmission').text)
            channel_config.append((channel_index, name, color, emission))
            channel_index += 1
    channel_config.sort(key=lambda x: x[-1])
    return channel_config


def czi_get_channel_config_dims(fh):
    # Probably more accurate?
    channel_config = []
    channel_index = 0
    for channel in fh.meta.findall('.//Dimensions/Channels/Channel'):
        color = channel.find('Color').text
        # Color appears to be in ARGB format. Drop the A since Matplotlib
        # prefers RGBA and we don't really deal with alpha values yet.
        color = f'#{color[3:]}'
        name = channel.find('Fluor').text.replace('Alexa Fluor ', 'AF')
        emission = int(channel.find('EmissionWavelength').text)
        channel_config.append((channel_index, name, color, emission))
        channel_index += 1
    channel_config.sort(key=lambda x: x[-1])
    return channel_config


def channels_from_filename(filename, channel_config):
    # This assumes that the names in the filename are ordered by emission value
    # (e.g., low to high).
    channels = []
    exclude = ('63x', '20x', '10x', 'CellCount', 'WF')
    order = [c for c in filename.stem.split('_')[0].split('-')[2:] if c not in exclude]
    if len(order) != len(channel_config):
        file_name = ', '.join(order)
        file_info = ', '.join(c[1] for c in channel_config)
        raise ValueError(f'Mismatch between channels in filename and file ({file_name} != {file_info})')
    for i, c in enumerate(order):
        channels.append({
            'name': c,
            'display_color': channel_config[i][2],
            'emission': channel_config[i][3],
        })
    return channels


def load_czi(filename, max_xy=1024, dtype='uint8'):
    filename = Path(filename)
    try:
        return _load_czi(filename, max_xy=max_xy, dtype=dtype)
    except Exception as e:
        # Errors raised by libCZI do not include the filename, which makes it
        # hard to identify the offending file when loading a folder.
        raise IOError(f'Unable to load {filename.name}: {e}') from e


def _load_czi(filename, max_xy=1024, dtype='uint8'):
    from aicspylibczi import CziFile
    fh = CziFile(filename)

    # Voxel size is in meters. Load and convert to microns.
    x_size = float(fh.meta.find(".//Scaling/Items/Distance[@Id='X']/Value").text)
    y_size = float(fh.meta.find(".//Scaling/Items/Distance[@Id='Y']/Value").text)
    try:
        z_size = float(fh.meta.find(".//Scaling/Items/Distance[@Id='Z']/Value").text)
    except AttributeError:
        z_size = x_size
    voxel_size = np.array([x_size, y_size, z_size]) * 1e6

    # Stage position is in microns?
    try:
        x_pos = float(fh.meta.find(".//ParameterCollection[@Id='MTBStageAxisX'/Position").text)
    except TypeError:
        x_pos = 0
    try:
        y_pos = float(fh.meta.find(".//ParameterCollection[@Id='MTBStageAxisY'/Position").text)
    except TypeError:
        y_pos = 0
    z_pos = 0
    origin = np.array([x_pos, y_pos, z_pos])

    try:
        rotation = float(fh.meta.find(".//SampleRotation").text)
    except AttributeError:
        # SampleRotation is not in widefield image files. This seems to work,
        # but is not tested.
        try:
            rotation = float(fh.meta.find(".//RoiRotation").text)
        except AttributeError:
            rotation = 0

    # Calculate the ordering of the channels so we can return them ordered from
    # lowest to highest emission wavelength. We don't actually need the name or
    # color, but I am leaving these in so that we can eventually do something
    # with them later.
    channel_config = czi_get_channel_config_dims(fh)
    channel_order = [c[0] for c in channel_config]
    channels = channels_from_filename(filename, channel_config)

    # Note that all units should be in microns since this is the most logical
    # unit for a confocal analysis.
    info = {
        # XYZ voxel size in microns (um).
        'voxel_size': voxel_size.astype(float).tolist(),
        # XYZ origin in microns (um).
        'lower': origin.astype(float).tolist(),
        # Store version number of cochleogram along with the data (in case we
        # need to recover this later to figure out bugs).
        'version': version('cochleogram'),
        # Reader used to read in data
        'reader': 'czi',
        'channels': channels,
        'rotation': rotation,
    }

    dims = dict(zip(fh.dims, fh.size))
    c_set = []
    for c in range(dims['C']):
        z_stack = []
        if 'Z' in dims:
            for z in range(dims['Z']):
                i = fh.read_mosaic(Z=z, C=c).squeeze()
                z_stack.append(i[..., np.newaxis])
        else:
            i = fh.read_mosaic(C=c).squeeze()
            z_stack.append(i[..., np.newaxis])

        c_set.append(np.concatenate(z_stack, axis=-1)[..., np.newaxis])
    img = np.concatenate(c_set, axis=-1)
    img = img / img.max(axis=(0, 1, 2))
    if 'in' in dtype:
        img *= 255

    # Coerce to dtype, reorder so that tile origin is in lower corner of image
    # (makes it easer to reconcile with plotting), and swap axes from YX to XY.
    # Final axes ordering should be XYZC where C is channel and origin of XY
    # should be in lower corner of screen. We also reorder the channels based
    # on their emission wavelength (i.e., lowest to highest wavelength) since
    # that's what's saved in the filename.
    img = img.astype(dtype)[::-1, :, :, channel_order].swapaxes(0, 1)
    return info, img


def list_pieces(path):
    p_piece = re.compile(r'.*piece_(\d+)\w?')
    pieces = []
    for path in Path(path).glob('*piece_*.*'):
        if path.name.endswith('.json'):
            continue
        piece = int(p_piece.match(path.stem).group(1))
        pieces.append(piece)
    return sorted(set(pieces))


def smooth_epochs(epochs):
    '''
    Given a 2D array of epochs in the format [[start time, end time], ...],
    identify and remove all overlapping epochs such that::
        [ epoch   ]        [ epoch ]
            [ epoch ]
    Will become::
        [ epoch     ]      [ epoch ]
    Epochs do not need to be ordered when provided; however, they will be
    returned ordered.
    '''
    if len(epochs) == 0:
        return epochs
    epochs = np.asarray(epochs)
    epochs.sort(axis=0)
    i = 0
    n = len(epochs)
    smoothed = []
    while i < n:
        lb, ub = epochs[i]
        i += 1
        while (i < n) and (ub >= epochs[i,0]):
            ub = epochs[i,1]
            i += 1
        smoothed.append((lb, ub))
    return np.array(smoothed)


def arc_origin(x, y):
    '''
    Determine most likely origin for arc
    '''
    def _fn(origin, xa, ya):
        xo, yo = origin
        d = np.sqrt((xa - xo) ** 2 + (ya - yo) ** 2)
        return np.sum(np.abs(d - d.mean()))
    result = optimize.minimize(_fn, (x.mean(), y.mean()), (x, y))
    return result.x


def arc_direction(x, y):
    '''
    Given arc defined by x and y, determine direction of arc

    Parameters
    ----------
    x : array
        x coordinates of vertices defining arc
    y : array
        y coordinates of vertices defining arc

    Returns
    -------
    direction : int
        -1 if arc sweeps clockwise (i.e., change in angle of vertices relative
        to origin is negative), +1 if arc sweeps counter-clockwise
    '''
    xo, yo = arc_origin(x, y)
    angles = np.unwrap(np.arctan2(y-yo, x-xo))
    sign = np.sign(np.diff(angles))
    if np.any(sign != sign[0]):
        raise ValueError('Cannot determine direction of arc')
    return sign[0]


def guess_cells(tile, spiral, width, spacing, channel, z_slice):
    log.info('Find cells within %fum of spiral and spaced %fum on channel %s', width, spacing, channel)
    x, y = spiral.interpolate(resolution=0.0001)
    i = tile.map(x, y, channel, width=width)
    xn, yn = find_nuclei(x, y, i, spacing=spacing)

    # Map to centroid
    xni, yni = tile.to_indices(xn, yn)

    image = tile.get_image(channel, z_slice).max(axis=-1)
    x_radius = tile.to_indices_delta(width, 'x')
    y_radius = tile.to_indices_delta(width, 'y')
    log.info('Searching for centroid within %ix%i pixels of spiral', x_radius, y_radius)
    xnic, ynic = find_centroid(xni, yni, image, x_radius, y_radius, 4)
    xnc, ync = tile.to_coords(xnic, ynic)
    log.info('Shifted points up to %.0f x %.0f microns',
                np.max(np.abs(xnc - xn)), np.max(np.abs(ync - yn)))
    return xnc, ync
