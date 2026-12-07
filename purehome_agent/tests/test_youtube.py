"""Busca do YouTube -> primeiro vídeo (1.8.2): leitura da página de resultados, sem rede."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.walter import youtube as yt  # noqa: E402

CMD = "am start -a android.intent.action.VIEW -d https://www.youtube.com/results?search_query=henrique+%26+juliano"


class TestYoutube(unittest.TestCase):
    def test_termo_e_troca(self) -> None:
        self.assertEqual(yt.termo_da_busca(CMD), "henrique & juliano")
        self.assertEqual(yt.termo_da_busca(CMD + " com.amazon.firetv.youtube"), "henrique & juliano")
        self.assertIsNone(yt.termo_da_busca("am start -a android.intent.action.VIEW -d https://www.youtube.com/watch?v=abc"))
        self.assertIsNone(yt.termo_da_busca("input keyevent KEYCODE_HOME"))
        self.assertEqual(yt.com_video(CMD + " com.amazon.firetv.youtube", "abcdefghijk"),
                         "am start -a android.intent.action.VIEW -d https://www.youtube.com/watch?v=abcdefghijk "
                         "com.amazon.firetv.youtube")

    def test_primeiro_video_comum(self) -> None:
        pagina = ('{"reelShelfRenderer":{"items":[{"shortsLockupViewModel":{"videoId":"SHORTxxxxxx"}}]},'
                  '"videoRenderer":{ "videoId": "Abc-_123XYZ","title":{}},"videoRenderer":{"videoId":"SEGUNDOxxxx"}')
        self.assertEqual(yt.video_da_pagina(pagina), "Abc-_123XYZ")
        lockup = '"lockupViewModel":{"contentImage":{},"contentId":"Lockup_1234","contentType":"LOCKUP_CONTENT_TYPE_VIDEO"}'
        self.assertEqual(yt.video_da_pagina(lockup), "Lockup_1234")
        self.assertIsNone(yt.video_da_pagina('"contentId":"PLaylist123","contentType":"LOCKUP_CONTENT_TYPE_PLAYLIST"'))


if __name__ == "__main__":
    unittest.main()
