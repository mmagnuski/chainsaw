"""Image archives and output files for experiment sessions."""

import csv
import hashlib
import os
import re
import shutil
from datetime import datetime
from glob import escape
from itertools import count
from pathlib import Path
from tempfile import NamedTemporaryFile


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


def archive_session_images(base_dir, participant, image_paths, *, stamp=None):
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
    stamp : str or None
        Pass the stamp reserved by SessionFiles to match existing outputs.
        Standalone calls allocate their own unique timestamp.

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
    if stamp is None:
        timestamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
        for attempt in count(1):
            stamp = timestamp if attempt == 1 else f'{timestamp}-{attempt}'
            stem = f'{participant}_{stamp}'
            session = archive / stem
            if _has_outputs(base_dir / 'data', stem):
                continue
            try:
                session.mkdir()
            except FileExistsError:
                continue
            break
    else:
        if not re.fullmatch(r'[0-9_-]+', stamp):
            raise ValueError('Invalid session timestamp.')
        session = archive / f'{participant}_{stamp}'
        session.mkdir()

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


def _has_outputs(directory, stem):
    # A previous session may have been partly moved off the acquisition PC.
    return ((directory / (stem + '.csv')).exists()
            or (directory / (stem + '.xlsx')).exists()
            or any(directory.glob(escape(stem) + '_*')))


class SessionFiles:
    def __init__(self, data_dir, subject_id, *, excel=False, base_dir=None):
        self.directory = Path(data_dir).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.subject_id = str(subject_id)
        if (not self.subject_id.strip()
                or re.search(r'[<>:"/\\|?*\x00-\x1f]', self.subject_id)):
            raise ValueError("Subject ID must be a filename component")
        self.base_dir = self.directory.parent if base_dir is None else Path(base_dir).resolve()
        timestamp = datetime.now().strftime('%Y%m%d_%H%M')
        self.excel = excel
        for number in count(1):
            self.stamp = timestamp if number == 1 else f"{timestamp}_{number:02d}"
            self.stem = f"{self.subject_id}_{self.stamp}"
            if (_has_outputs(self.directory, self.stem)
                    or (self.base_dir / 'img-previous' / self.stem).exists()):
                continue
            self._paths = {}
            try:
                self.path('.csv')
                if excel:
                    self.path('.xlsx')
            except OSError as exc:
                for path in self._paths.values():
                    path.unlink()
                if isinstance(exc, FileExistsError):
                    continue
                raise
            break

    def archive_images(self, image_paths):
        """Snapshot the selected stimuli under the same name as the data."""
        return archive_session_images(self.base_dir, self.subject_id, image_paths,
                                      stamp=self.stamp)

    def path(self, suffix):
        """Reserve an output on first use and reuse it for later trial saves."""
        if suffix not in self._paths:
            filename = self.stem + suffix
            if Path(filename).name != filename:
                raise ValueError("Output suffix must be a filename component")
            path = self.directory / filename
            path.touch(exist_ok=False)
            self._paths[suffix] = path
        return self._paths[suffix]

    def save_snapshot(self, data):
        """Replace each output only after its new snapshot has been written."""
        for suffix in (('.csv', '.xlsx') if self.excel else ('.csv',)):
            path = self.path(suffix)
            with NamedTemporaryFile(dir=self.directory, suffix=suffix, delete=False) as tmp:
                temp_path = Path(tmp.name)
            try:
                if suffix == '.csv':
                    data.to_csv(temp_path)
                else:
                    data.to_excel(temp_path)
                temp_path.replace(path)
            finally:
                temp_path.unlink(missing_ok=True)
