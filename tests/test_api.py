import unittest
from unittest.mock import patch
from routes_api import fetch_routes
from route_planner import analyse_routes
from spatial_index import CameraIndex


class APITests(unittest.TestCase):
    @patch('routes_api.requests.post')
    def test_real_adapter_to_analysis(self, post):
        post.return_value.json.return_value = {'routes': [{'description': 'test', 'distanceMeters': 1500, 'duration': '120.5s', 'polyline': {'encodedPolyline': '??'}}]}
        rows = analyse_routes('51,0', 'London', CameraIndex([]), 'fake-key', avoid='tolls,ferries')
        self.assertEqual(rows[0].distance_km, 1.5)
        self.assertEqual(rows[0].duration_min, 2.0)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(post.call_args.kwargs['headers']['X-Goog-Api-Key'], 'fake-key')
        self.assertEqual(post.call_args.kwargs['json']['origin']['location']['latLng']['latitude'], 51)
        self.assertTrue(post.call_args.kwargs['json']['routeModifiers']['avoidFerries'])

    @patch('routes_api.requests.post')
    def test_schema_failure_not_success(self, post):
        for data in ({}, [], {'routes': [{'distanceMeters': 1}]}):
            post.return_value.json.return_value = data
            with self.assertRaises(ValueError):
                fetch_routes('a', 'b', 'fake')

    @patch('routes_api.requests.post')
    def test_error_does_not_disclose_key_or_retry(self, post):
        import requests
        post.side_effect = requests.ConnectionError('fake-secret https://example.invalid')
        with self.assertRaises(ValueError) as error:
            fetch_routes('a', 'b', 'fake-secret')
        self.assertNotIn('fake-secret', str(error.exception))
        self.assertEqual(post.call_count, 1)

    @patch('routes_api.requests.post')
    def test_invalid_avoid_refused_before_request(self, post):
        with self.assertRaises(ValueError):
            fetch_routes('a', 'b', 'fake', avoid='unsupported')
        post.assert_not_called()
