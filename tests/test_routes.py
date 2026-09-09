import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from camera_db import SpeedCamera
from spatial_index import CameraIndex
from route_planner import decode_polyline, export_cameras_kml, score_route, analyse_routes


class RouteTests(unittest.TestCase):
    def test_reference_polyline(self):
        self.assertEqual(decode_polyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@'), [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)])

    def test_malformed_polyline_is_validation_error(self):
        for value in ('_', '?', '\x00?', '~~~~~~~~~~~~??'):
            with self.assertRaises(ValueError):
                decode_polyline(value)

    def test_xml_escaping_and_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            camera = SpeedCamera(51, 0, 30, 'fixed', -1, 'A & B <road> — café', 'manual')
            output = Path(tmp) / 'nested' / 'cameras.kml'
            export_cameras_kml([camera], str(output))
            root = ET.parse(output).getroot()
            descriptions = [x.text for x in root.iter() if x.tag.endswith('description')]
            self.assertTrue(any(camera.road_name in text for text in descriptions))

    def test_sparse_segment_detects_midpoint(self):
        camera = SpeedCamera(51, 0.005, 30, 'fixed', -1, '', 'manual')
        hits = score_route([(51, 0), (51, 0.01)], CameraIndex([camera]), 30)
        self.assertEqual(len(hits), 1)
        self.assertLess(hits[0].distance_to_route_m, 1)

    def test_nearest_match_not_first_sample(self):
        camera = SpeedCamera(51, 0, 30, 'fixed', -1, '', 'manual')
        hits = score_route([(51, 0.0005), (51, 0)], CameraIndex([camera]), 100, sample_interval=1)
        self.assertEqual(len(hits), 1)
        self.assertAlmostEqual(hits[0].distance_to_route_m, 0, places=5)

    def test_invalid_scoring_inputs(self):
        for interval in (0, -1, 1.5):
            with self.assertRaises(ValueError):
                score_route([(51, 0)], CameraIndex([]), sample_interval=interval)

    def test_multiple_legs_are_counted(self):
        route = {'legs': [{'distance': {'value': 1000}, 'duration': {'value': 60}}, {'distance': {'value': 2000}, 'duration': {'value': 120}}], 'overview_polyline': {'points': '??'}}
        with patch('route_planner.fetch_routes', return_value=[route]):
            result = analyse_routes('a', 'b', CameraIndex([]), 'fake')[0]
        self.assertEqual(result.distance_km, 3)
        self.assertEqual(result.duration_min, 3)


if __name__ == '__main__':
    unittest.main()
