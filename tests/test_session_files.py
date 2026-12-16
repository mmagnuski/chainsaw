"""Checks for portable session images and their zero-based image IDs."""

import csv
import hashlib
import os
import shutil
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from chainsaw.session_files import SessionFiles, archive_session_images


class SessionImageTests(unittest.TestCase):
    def test_shared_session_name_and_partial_exports(self):
        with TemporaryDirectory() as temp, patch('chainsaw.session_files.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 16, 15, 30)
            root = Path(temp)
            data = root / 'data'
            (root / 'photo.jpg').write_bytes(b'original')
            first = SessionFiles(data, 'P01')
            _, folder, _ = first.archive_images('photo.jpg')
            self.assertEqual(folder.name, first.stem)
            first.path('.csv').unlink()  # only the archive remains
            second = SessionFiles(data, 'P01')
            self.assertEqual(second.stem, first.stem + '_02')
            log = second.path('_main_I_trig.log')
            log.write_bytes(b'previous log')
            second.path('.csv').unlink()  # only a phase log remains
            third = SessionFiles(data, 'P01')
            self.assertEqual(third.stem, first.stem + '_03')
            (root / 'photo.jpg').write_bytes(b'changed')
            _, new_folder, _ = third.archive_images('photo.jpg')
            self.assertEqual(new_folder.name, third.stem)
            self.assertEqual((new_folder / 'photo.jpg').read_bytes(), b'changed')
            self.assertEqual((folder / 'photo.jpg').read_bytes(), b'original')
            self.assertEqual(log.read_bytes(), b'previous log')

    def test_order_deduplication_and_portable_copy(self):
        with TemporaryDirectory() as export_dir:
            exported = Path(export_dir) / 'session'
            with TemporaryDirectory() as temp:
                root = Path(temp)
                pictures = root / 'pictures'
                pictures.mkdir()
                names = ['żółw.png', 'alpha.jpg', 'beta.jpg']
                for name in names:
                    (pictures / name).write_bytes(name.encode('utf-8'))

                paths = [Path('pictures') / name for name in names]
                _, first, ordered = archive_session_images(root, 'P01', iter(paths))
                self.assertEqual(ordered, names)
                shutil.copytree(first, exported)

                renamed = pictures / 'renamed.png'
                (pictures / names[0]).rename(renamed)
                (pictures / names[1]).write_bytes(b'new photograph')
                _, second, _ = archive_session_images(root, 'P02', [renamed, paths[1]])
                self.assertEqual((second / renamed.name).read_bytes(), names[0].encode())
                self.assertEqual((second / names[1]).read_bytes(), b'new photograph')
                self.assertEqual((first / names[1]).read_bytes(), names[1].encode())
                self.assertFalse(os.path.samefile(renamed, first / names[0]))

                pool = first.parent / '_objects'
                digest = hashlib.sha256(renamed.read_bytes()).hexdigest()
                if (pool / digest).exists():
                    self.assertTrue(os.path.samefile(first / names[0], pool / digest))
                    self.assertTrue(os.path.samefile(second / renamed.name, pool / digest))
                    self.assertEqual(len(list(pool.iterdir())), 4)

            # The original archive and its pool are gone. Only the export remains.
            with (exported / 'images.csv').open(encoding='utf-8') as manifest:
                rows = list(csv.DictReader(manifest))
            expected = [{'image_id': str(slot), 'filename': name,
                         'sha256': hashlib.sha256(name.encode()).hexdigest()}
                        for slot, name in enumerate(names)]
            self.assertEqual(rows, expected)
            for name in names:
                self.assertEqual((exported / name).read_bytes(), name.encode())

    def test_copy_fallback_and_timestamp_collisions(self):
        with TemporaryDirectory() as temp, patch('chainsaw.session_files.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 9, 15, 30)
            root = Path(temp)
            (root / 'photo.jpg').write_bytes(b'photo')
            stamp, first, _ = archive_session_images(root, 'P01', 'photo.jpg')
            with patch('chainsaw.session_files.os.link', side_effect=OSError('unsupported')):
                stamp2, second, _ = archive_session_images(root, 'P01', 'photo.jpg')
                self.assertEqual(stamp2, stamp + '-2')
                self.assertFalse(os.path.samefile(first / 'photo.jpg', second / 'photo.jpg'))
                self.assertEqual((second / 'photo.jpg').read_bytes(), b'photo')

                # Data still reserve the first timestamp after that session is moved.
                data = root / 'data'
                data.mkdir()
                (data / f'P01_{stamp}_main_I.csv').touch()
                first.rename(root / 'exported')
                (root / 'photo.jpg').write_bytes(b'different photo')
                stamp3, third, _ = archive_session_images(root, 'P01', 'photo.jpg')
                self.assertEqual(stamp3, stamp + '-3')
                self.assertEqual((third / 'photo.jpg').read_bytes(), b'different photo')
                self.assertEqual((root / 'exported' / 'photo.jpg').read_bytes(), b'photo')

    def test_ambiguous_names_and_failed_snapshot(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, 'distinct filename'):
                archive_session_images(root, 'P01', ['left/photo.png', 'right/PHOTO.png'])
            with self.assertRaisesRegex(ValueError, 'manifest'):
                archive_session_images(root, 'P01', ['images.csv'])
            (root / 'a.png').write_bytes(b'first image')
            with self.assertRaises(FileNotFoundError):
                archive_session_images(root, 'P01', ['a.png', 'missing.png'])
            self.assertEqual(list((root / 'img-previous').glob('P01_*')), [])
