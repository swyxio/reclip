import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cloudflare import downloader

URL = 'https://example.invalid:8443/watch'
OK = SimpleNamespace(returncode=0, stderr='', stdout='{}')
FAIL = SimpleNamespace(returncode=1, stderr='ERROR: Media could not be read', stdout='')


class DownloaderTests(unittest.TestCase):
    def test_preview_and_download_use_same_first_video(self):
        for extra in (['-j'], ['-f', downloader.video_selector('low')]):
            run = Mock(return_value=OK)
            downloader.execute({'url': URL}, extra, 60, None, run)
            argv = run.call_args.args[0]
            self.assertIn('--no-playlist', argv)
            self.assertEqual(argv[argv.index('--playlist-items') + 1], '1')
            self.assertEqual(argv[-2:], ['--', URL])

    def test_origin_profile_sends_origin_and_referer(self):
        run = Mock(return_value=OK)
        _, strategy = downloader.execute({'url': URL, 'strategy': 'origin'}, ['-j'], 60, None, run)
        argv = run.call_args.args[0]
        self.assertEqual(strategy, 'origin')
        self.assertEqual(argv[argv.index('--referer') + 1], 'https://example.invalid:8443/')
        self.assertEqual(argv[argv.index('--add-headers') + 1], 'Origin:https://example.invalid:8443')

    def test_auto_traverses_ordinary_referer_before_origin(self):
        run = Mock(side_effect=[FAIL] * 4 + [OK])
        _, strategy = downloader.execute({'url': URL, 'strategy': 'auto'}, ['-j'], 60, None, run)
        self.assertEqual(strategy, 'origin')
        previous = run.call_args_list[-2].args[0]
        self.assertIn('--referer', previous)
        self.assertNotIn('Origin:https://example.invalid:8443', previous)

    def test_rate_limit_stops_even_if_not_last_line(self):
        run = Mock(return_value=SimpleNamespace(
            returncode=1,
            stderr='ERROR: HTTP Error 429: Too Many Requests\nERROR: No media found',
        ))
        with self.assertRaisesRegex(RuntimeError, 'rate-limited'):
            downloader.execute({'url': URL, 'strategy': 'auto'}, [], 60, None, run)
        self.assertEqual(run.call_count, 1)

    def test_retry_cleans_its_partial_and_shares_one_deadline(self):
        with tempfile.TemporaryDirectory() as temp:
            partial = Path(temp, 'video.webm.part')
            unrelated = Path(temp, 'not-a-video.txt')
            unrelated.touch()

            def run(argv, remaining, workdir):
                self.assertEqual(workdir, temp)
                if '--user-agent' not in argv:
                    self.assertEqual(remaining, 60)
                    partial.touch()
                    return FAIL
                self.assertEqual(remaining, 25)
                self.assertFalse(partial.exists())
                self.assertTrue(unrelated.exists())
                return OK

            with patch.object(downloader.time, 'monotonic', side_effect=[100, 100, 135]):
                _, strategy = downloader.execute({'url': URL, 'strategy': 'auto'}, [], 60, temp, run)
            self.assertEqual(strategy, 'browser')

    def test_does_not_start_attempt_after_timeout(self):
        run = Mock(return_value=FAIL)
        with patch.object(downloader.time, 'monotonic', side_effect=[100, 100, 160]):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                downloader.execute({'url': URL, 'strategy': 'auto'}, [], 60, None, run)
        self.assertEqual(run.call_count, 1)

    def test_header_values_are_redacted_before_truncating(self):
        secret = 'test-private-' * 300
        run = Mock(return_value=SimpleNamespace(returncode=1, stderr=URL + ' ' + secret))
        with self.assertRaises(RuntimeError) as exc:
            downloader.execute({'url': URL, 'headers': 'Cookie:' + secret}, [], 60, None, run)
        self.assertEqual(str(exc.exception), 'All strategies failed. default: [URL] [redacted]')

    def test_selected_quality_for_muxed_and_separate_audio(self):
        try:
            from yt_dlp import YoutubeDL
        except ImportError:
            self.skipTest('yt-dlp unavailable')
        for audio_codec, expected in [('aac', 'low'), (None, 'low'), ('none', 'low+audio')]:
            with self.subTest(audio_codec=audio_codec):
                low = {'format_id': 'low', 'height': 180, 'vcodec': 'h264', 'url': URL + '/low.mp4'}
                if audio_codec:
                    low['acodec'] = audio_codec
                high = {**low, 'format_id': 'high', 'height': 360, 'acodec': 'aac', 'url': URL + '/high.mp4'}
                formats = [low, high]
                if audio_codec == 'none':
                    formats.append({'format_id': 'audio', 'vcodec': 'none', 'acodec': 'aac',
                                    'url': URL + '/audio.m4a'})
                info = {'id': 'fixture', 'title': 'Fixture', 'extractor': 'generic',
                        'extractor_key': 'Generic', 'webpage_url': URL, 'formats': formats}
                with YoutubeDL({'quiet': True, 'format': downloader.video_selector('low')},
                               auto_init=False) as ydl:
                    selected = ydl.process_ie_result(info, download=False)
                self.assertEqual(selected['format_id'], expected)


if __name__ == '__main__':
    unittest.main()
