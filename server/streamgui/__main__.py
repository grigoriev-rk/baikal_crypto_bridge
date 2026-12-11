import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import envload          # noqa: E402 — .env из корня, ДО чтения BAIKAL_*
envload.load()

from streamgui.app import main  # noqa: E402

main()
