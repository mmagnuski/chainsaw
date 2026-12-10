"""Portable, space-efficient image archives for experiment sessions."""

import csv
import hashlib
import os
import re
import shutil
from datetime import datetime
from glob import escape
from itertools import count
from pathlib import Path


def _archive_image(source, destination, pool):
    # Hash and archive the same bytes even if the source changes during setup.
    content = source.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    shared = pool / digest
    if not shared.exists():
        destination.write_bytes(content)
        try:
            # Publish only a complete file. Never link to the editable input.
            os.link(destination, shared)
        except FileExistsError:
            # Another session just published these bytes. Use its copy below.
            destination.unlink()
        except OSError:
            # The session already has a standalone copy on a non-linking drive.
            return digest
        else:
            return digest

    if shared.read_bytes() != content:
        raise ValueError(f'Archived image content differs from its SHA-256 name: {shared}')
    try:
        os.link(shared, destination)
    except OSError:
        destination.write_bytes(content)
    return digest


def archive_session_images(base_dir, participant, image_paths):
    """Archive one session's images in the order of their zero-based image IDs.

    Parameters
    ----------
    base_dir : path-like
        Experiment directory. The archive is stored in its img-previous folder.
        Existing participant files in its data folder also reserve timestamps.
    participant : str
        Participant ID used in both the session folder and data filenames.
    image_paths : path-like or iterable of path-like
        A single image or paths in stimulus order, absolute or relative to
        base_dir. Filenames must be distinct within the flat session folder.

    Returns
    -------
    stamp : str
        Local timestamp, with a numeric suffix if needed to avoid collisions.
    session : pathlib.Path
        Directory containing the archived images and images.csv.
    filenames : list of str
        Original filenames in image-ID order. Load images from session / name.
    """
    base_dir = Path(base_dir)
    if not participant.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]', participant):
        raise ValueError('Enter a nonempty participant ID suitable for a filename.')

    if isinstance(image_paths, (str, os.PathLike)):
        image_paths = [image_paths]
    sources = [base_dir / path for path in image_paths]
    if not sources:
        raise ValueError('Provide at least one image to archive.')
    filenames = [source.name for source in sources]
    unique_names = {name.casefold() for name in filenames}
    if 'images.csv' in unique_names:
        raise ValueError('images.csv is reserved for the session manifest.')
    if len(unique_names) != len(filenames):
        raise ValueError('Each archived image needs a distinct filename, ignoring case.')

    archive = base_dir / 'img-previous'
    pool = archive / '_objects'
    pool.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    for attempt in count(1):
        stamp = timestamp if attempt == 1 else f'{timestamp}-{attempt}'
        stem = f'{participant}_{stamp}'
        session = archive / stem
        # A previous image folder may already have been moved off this machine.
        if any((base_dir / 'data').glob(escape(stem) + '_*')):
            continue
        try:
            session.mkdir()
        except FileExistsError:
            continue
        break

    try:
        with (session / 'images.csv').open('x', encoding='utf-8', newline='') as manifest:
            writer = csv.writer(manifest)
            writer.writerow(['image_id', 'filename', 'sha256'])
            for slot, path in enumerate(sources):
                digest = _archive_image(path, session / path.name, pool)
                writer.writerow([slot, path.name, digest])
    except Exception:
        shutil.rmtree(session)
        raise
    return stamp, session, filenames
