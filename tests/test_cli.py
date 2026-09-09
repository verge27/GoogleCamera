import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from camera_db import CameraDatabase, SpeedCamera
from route_planner import main


class CLITests(unittest.TestCase):
    def test_database_to_route_json_through_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'cameras.json'
            CameraDatabase([SpeedCamera(0, 0, 30, 'fixed', -1, '', 'manual')], 1, {}).save(db)
            argv = ['route_planner.py', 'a', 'b', '--database', str(db), '--json']
            response = {'routes': [{'distanceMeters': 100, 'duration': '60s', 'polyline': {'encodedPolyline': '??'}}]}
            with patch('sys.argv', argv), patch('route_planner.get_api_key', return_value='fixture'), patch('routes_api.requests.post') as post, contextlib.redirect_stdout(io.StringIO()) as out:
                post.return_value.json.return_value = response
                self.assertIsNone(main())
            result = json.loads(out.getvalue())
            self.assertEqual(result[0]['camera_count'], 1)
            self.assertEqual(post.call_count, 1)

    def test_missing_database_returns_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch('sys.argv', ['route_planner.py', 'a', 'b', '--database', str(Path(tmp) / 'absent.json')]):
                self.assertEqual(main(), 1)
