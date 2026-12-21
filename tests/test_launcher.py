import subprocess
import sys
from unittest.mock import patch

import pytest

from hqbuddy import launcher


@pytest.mark.skipif(sys.platform != "win32", reason="Windows GUI launch flags")
def test_hqui_isolates_console(tmp_path):
    project = tmp_path / "my project.hqprj"
    version = dict(hqui_path=sys.executable, has_hqui=True, semver="1", build="1")
    with patch.object(launcher.subprocess, "Popen") as spawn:
        launcher.launch_tool(version, "hqui", [str(project)])
    spawn.assert_called_once_with(
        [sys.executable, str(project)],
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
