"""TMDB import regression tests use fixture responses; never need credentials or network."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from build import parse_year, load_diary
from format_diary import format_diaries
from import_tmdb import discover_references, fetch_metadata, import_titles, request_bytes, find_letterboxd
from test_diary import write_diary, viewing
from tmdb import parse_reference


class TMDBTest(unittest.TestCase):
    def setUp(self):
        self.link_probe = patch('import_tmdb.find_letterboxd', return_value='')
        self.link_probe.start()
        self.addCleanup(self.link_probe.stop)

    def root(self, directory, rows):
        root = Path(directory)
        write_diary(root, rows)
        return root

    def test_url_canonicalization(self):
        for url in ['https://www.themoviedb.org/tv/124834/',
                    'https://themoviedb.org/tv/124834-heartstopper?language=en#cast',
                    '[Heartstopper](https://www.themoviedb.org/tv/124834)']:
            self.assertEqual(parse_reference(url), 'tv/124834')
        self.assertEqual(parse_reference('https://www.themoviedb.org/movie/1751639/'), 'movie/1751639')
        self.assertIsNone(parse_reference('Young Royals'))
        for url in ['https://evil.test/tv/124834', 'https://www.themoviedb.org/person/1',
                    'https://www.themoviedb.org/tv/1/season/2', 'https://www.themoviedb.org/tv/0']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_reference(url)

    def test_read_token_and_v3_api_key_authentication(self):
        from unittest.mock import MagicMock
        for secret, expected_query in [('fixture-read-token', False), ('a' * 32, True), ('Bearer fixture-read-token', False)]:
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'{}'
            with patch('import_tmdb.urlopen', return_value=response) as open_url:
                request_bytes('https://api.themoviedb.org/3/tv/124834?language=en-US', secret)
            request = open_url.call_args.args[0]
            if expected_query:
                self.assertIn('api_key=', request.full_url)
                self.assertIsNone(request.get_header('Authorization'))
            else:
                self.assertNotIn('api_key=', request.full_url)
                self.assertEqual(request.get_header('Authorization'), 'Bearer fixture-read-token')

    def test_discovery_fetches_each_title_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834'), viewing(url='https://www.themoviedb.org/tv/124834-heartstopper', date='2026-10', seasons='all', rewatch=True)])
            self.assertEqual(discover_references(root), ['tv/124834'])
            with patch('import_tmdb.fetch_metadata', return_value={'metadataVersion': 3, 'title': 'Heartstopper', 'poster': ''}) as fetch:
                import_titles(root, root / 'cache', token='fixture-token')
                self.assertEqual(fetch.call_count, 1)
            with patch('import_tmdb.fetch_metadata') as fetch:
                import_titles(root, root / 'cache')
                fetch.assert_not_called()

    def test_watchlist_only_reference_is_imported_and_published_in_yaml_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834')])
            watchlist = root / 'watchlist.yaml'
            watchlist.write_text(
                '- url: https://www.themoviedb.org/tv/999\n'
                '  tags: [next]\n'
                '- url: https://www.themoviedb.org/tv/124834\n'
            )
            cache = root / '.cache/tmdb'
            self.assertEqual(discover_references(root), ['tv/124834', 'tv/999'])
            with patch('import_tmdb.fetch_metadata', side_effect=[
                {'metadataVersion': 3, 'id': 'tmdb:tv/124834', 'title': 'Heartstopper', 'poster': ''},
                {'metadataVersion': 3, 'id': 'tmdb:tv/999', 'title': 'Upcoming', 'poster': ''},
            ]):
                import_titles(root, cache, token='fixture-token', write_names=True)
            format_diaries(root)
            output = load_diary(root)
            self.assertIn('name: "Upcoming"', watchlist.read_text())
            self.assertEqual([entry['title'] for entry in output['watchlist']], ['Upcoming', 'Heartstopper'])
            self.assertEqual(output['watchlist'][0]['tags'], ['next'])
            self.assertEqual([entry['title'] for entry in output['entries']], ['Heartstopper'])

    def test_new_links_need_token_and_leave_no_partial_catalogue(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834')])
            with self.assertRaisesRegex(ValueError, 'TMDB_READ_ACCESS_TOKEN'):
                import_titles(root, root / 'cache')
            self.assertFalse((root / 'cache/catalogue.json').exists())
            with patch('import_tmdb.fetch_metadata', side_effect=ValueError('Not found')):
                with self.assertRaisesRegex(ValueError, 'Not found'):
                    import_titles(root, root / 'cache', token='fixture-token')
            self.assertFalse((root / 'cache/catalogue.json').exists())

    def test_metadata_and_poster_saved_without_credentials(self):
        payload = {'id': 124834, 'name': 'Heartstopper', 'first_air_date': '2022-04-22',
                   'poster_path': '/fixture.jpg', 'genres': [{'name': 'Drama'}], 'overview': 'A story.',
                   'number_of_seasons': 3, 'number_of_episodes': 24, 'status': 'Ended',
                   'seasons': [{'season_number': 1, 'name': 'Season 1', 'air_date': '2022-04-22', 'episode_count': 8, 'overview': 'First season.'},
                               {'season_number': 4, 'name': 'Season 4', 'air_date': None, 'episode_count': 0}]}
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            with patch('import_tmdb.request_bytes', side_effect=[json.dumps(payload).encode(), b'poster-fixture']) as request:
                metadata = fetch_metadata('tv/124834', 'fixture-secret', cache)
            self.assertEqual(metadata['title'], 'Heartstopper')
            self.assertEqual(metadata['year'], 2022)
            self.assertEqual(metadata['source'], 'TMDB')
            self.assertEqual(metadata['metadataVersion'], 3)
            self.assertEqual(metadata['numberOfSeasons'], 3)
            self.assertEqual(metadata['numberOfEpisodes'], 24)
            self.assertEqual(metadata['showStatus'], 'Ended')
            self.assertEqual(metadata['seasonDetails'][0]['airDate'], '2022-04-22')
            self.assertEqual(metadata['seasonDetails'][0]['episodeCount'], 8)
            self.assertEqual(metadata['seasonDetails'][0]['url'], 'https://www.themoviedb.org/tv/124834/season/1')
            self.assertIsNone(metadata['seasonDetails'][1]['airDate'])
            self.assertEqual(metadata['seasonDetails'][1]['episodeCount'], 0)
            self.assertEqual(metadata['poster'], 'assets/posters/tmdb/tv-124834.jpg')
            self.assertEqual((cache / 'posters/tv-124834.jpg').read_bytes(), b'poster-fixture')
            self.assertNotIn('fixture-secret', json.dumps(metadata))
            self.assertIn('/3/tv/124834?', request.call_args_list[0].args[0])

    def test_missing_poster_reimports_and_refresh_reimports(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834')])
            cache = root / 'cache'
            cache.mkdir()
            (cache / 'catalogue.json').write_text(json.dumps({'tv/124834': {'poster': 'assets/posters/tmdb/tv-124834.jpg'}}))
            with patch('import_tmdb.fetch_metadata', return_value={'poster': ''}) as fetch:
                import_titles(root, cache, token='fixture-token')
                self.assertEqual(fetch.call_count, 1)
            with patch('import_tmdb.fetch_metadata', return_value={'poster': ''}) as fetch:
                import_titles(root, cache, token='fixture-token', refresh=True)
                self.assertEqual(fetch.call_count, 1)

    def test_movie_uses_movie_endpoint_and_blank_seasons(self):
        payload = {'id': 1751639, 'title': 'Fixture Film', 'release_date': '', 'poster_path': None}
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/movie/1751639/', seasons=[], rewatch=True, tags=['queer'])])
            with patch('import_tmdb.request_bytes', return_value=json.dumps(payload).encode()) as request:
                metadata = fetch_metadata('movie/1751639', 'fixture-token', root / 'cache')
            self.assertIn('/3/movie/1751639?', request.call_args.args[0])
            entries = parse_year(root / 'diary/2026.yaml', {'movie/1751639': metadata})
            self.assertEqual(entries[0]['title'], 'Fixture Film')
            self.assertEqual(entries[0]['seasons'], [])
            self.assertEqual(entries[0]['mediaType'], 'movie')

    def test_yaml_name_writeback_reuses_cached_titles_without_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834')])
            cache = root / 'cache'
            cache.mkdir()
            (cache / 'catalogue.json').write_text(json.dumps({'tv/124834': {'metadataVersion':3, 'title':'Heartstopper', 'poster':''}}))
            with patch('import_tmdb.fetch_metadata') as fetch:
                import_titles(root, cache, write_names=True)
                fetch.assert_not_called()
            self.assertIn('name: "Heartstopper"', (root / 'diary/2026.yaml').read_text())

    def test_letterboxd_rejects_same_title_with_different_tmdb_id(self):
        from unittest.mock import MagicMock
        response = MagicMock()
        response.__enter__.return_value.url = 'https://letterboxd.com/film/heartstopper/'
        response.__enter__.return_value.read.return_value = b'<a href="https://www.themoviedb.org/movie/10124">TMDB</a>'
        with patch('import_tmdb.urlopen', return_value=response):
            self.assertEqual(find_letterboxd('tv/124834', 'Heartstopper', 2022), '')
        response.__enter__.return_value.url = 'https://letterboxd.com/film/behind-your-touch/'
        response.__enter__.return_value.read.return_value = b'<a href="https://www.themoviedb.org/tv/210107">TMDB</a>'
        with patch('import_tmdb.urlopen', return_value=response):
            self.assertEqual(find_letterboxd('tv/210107', 'Behind Your Touch', 2023), 'https://letterboxd.com/film/behind-your-touch/')

    def test_uncached_reference_reports_location(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.root(directory, [viewing(url='https://www.themoviedb.org/tv/124834')])
            with self.assertRaisesRegex(ValueError, r'2026.yaml:1:.*not cached'):
                parse_year(root / 'diary/2026.yaml', {})


if __name__ == '__main__':
    unittest.main()
