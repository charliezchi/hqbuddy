"""Shared helpers for offline SoC CLI tests (A layer)."""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def isolated_env(appdata: Path, home: Path, path_dirs=None, extra=None) -> dict:
    env = os.environ.copy()
    env["APPDATA"] = str(appdata)
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env["PATH"] = os.pathsep.join(
        [str(p) for p in (path_dirs or [])]
        + [
            os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
            os.environ.get("SystemRoot", r"C:\Windows"),
        ]
    )
    env["PYTHONPATH"] = str(REPO_ROOT) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    for k in ("HQ", "XIST", "HQFPGA_ROOT", "MODELSIM"):
        env.pop(k, None)
    if extra:
        env.update(extra)
    (appdata).mkdir(parents=True, exist_ok=True)
    (home).mkdir(parents=True, exist_ok=True)
    return env


def run_soc(args, cwd, env, timeout=120, json_mode=False):
    argv = [sys.executable, "-m", "hqbuddy", "-soc"] + list(args)
    if json_mode and "--json" not in argv:
        argv.append("--json")
    r = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, timeout=timeout)
    data = None
    if json_mode:
        text = r.stdout.decode("utf-8")
        data = json.loads(text)
    return (
        r.returncode,
        r.stdout.decode("utf-8", "replace"),
        r.stderr.decode("utf-8", "replace"),
        data,
    )


def write_fake_arm_tools(
    directory: Path, *, dumpmachine="arm-none-eabi", make_success=True, log_file=None
) -> dict:
    """Create .cmd stub tools returning probe outputs and building fake artifacts."""
    directory.mkdir(parents=True, exist_ok=True)
    log = str(log_file or directory / "calls.log")
    gcc = directory / "arm-none-eabi-gcc.cmd"
    gcc.write_text(
        "@echo off\r\n"
        f'echo gcc %*>> "{log}"\r\n'
        'if "%~1"=="-dumpmachine" (\r\n'
        f"  echo {dumpmachine}\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        'if "%~1"=="--version" (\r\n'
        "  echo arm-none-eabi-gcc fake 15.2.1\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "exit /b 1\r\n",
        encoding="ascii",
    )
    objcopy = directory / "arm-none-eabi-objcopy.cmd"
    objcopy.write_text(
        "@echo off\r\n"
        f'echo objcopy %*>> "{log}"\r\n'
        'if "%~1"=="--version" (\r\n'
        "  echo GNU objcopy fake 2.44\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "exit /b 0\r\n",
        encoding="ascii",
    )
    make = directory / "make.cmd"
    if make_success:
        make.write_text(
            "@echo off\r\n"
            f'echo make %*>> "{log}"\r\n'
            'if "%~1"=="--version" (\r\n'
            "  echo GNU Make 4.4.1\r\n"
            "  exit /b 0\r\n"
            ")\r\n"
            "if not exist build mkdir build\r\n"
            "echo FAKEELF>build\\fw.elf\r\n"
            "echo FAKEFW>build\\fw.bin\r\n"
            "exit /b 0\r\n",
            encoding="ascii",
        )
    else:
        make.write_text(f'@echo off\r\necho make %*>> "{log}"\r\nexit /b 1\r\n', encoding="ascii")
    return {
        "dir": str(directory),
        "log": log,
        "gcc": str(gcc),
        "objcopy": str(objcopy),
        "make": str(make),
    }


def minimal_sk7z_zip(
    path: Path, *, extra_entries=None, hqprj_extra="", include_wrapper=True
) -> Path:
    from zipfile import ZipFile

    root = "SK7Z-80_XIST_STAR_demo_2026_1217"
    hqprj = (
        "VERSION=hqui_project_3.0\n"
        "PROJ_NAME=hq_prj\n"
        "OUT_DIR=hq_run\n"
        "FAMILY=SHARK\n"
        "DIE=SK7Z-80-D1\n"
        "PACKAGES=U100\n"
        "SPEEDS=8\n"
        "CONDITION=CI\n"
        "TOP_MODULE=demo_top\n"
        "FILE_TC=$WORK_DIR$constraint/constraint.sdc\n"
        "FILE_PC=$WORK_DIR$constraint/constraint.upc\n"
        "FILE_SRC=$WORK_DIR$rtl/demo_top.v\n"
        "FILE_SRC=$WORK_DIR$ipcore_dir/STAR_Processor/xsIP_STAR_Processor.v\n"
        "FILE_TIME=1\nFILE_TIME=2\nFILE_TIME_CST=1\nFILE_TIME_CST=1\n" + hqprj_extra
    )
    files = {
        f"{root}/ex4_uart/FPGA_Prj/hq_prj.hqprj": hqprj,
        f"{root}/ex4_uart/FPGA_Prj/rtl/demo_top.v": "module demo_top; endmodule\n",
        f"{root}/ex4_uart/FPGA_Prj/constraint/constraint.sdc": "create_clock -period 40 [get_ports CLK_IN] -name CLK_IN\n",
        f"{root}/ex4_uart/FPGA_Prj/constraint/constraint.upc": 'phycst.start\nphycst.pin.set {CLK_IN} G1 -attr "IO_TYPE=LVCMOS33"\nphycst.end\n',
        f"{root}/ex4_uart/MCU_Prj/User/main.c": '#include <stdio.h>\nint main(void){printf("UART demo ready\\r\\n");for(;;){}}\n',
        f"{root}/ex4_uart/MCU_Prj/Lib/CMSIS/Core/Include/core_armv8mml.h": "/* fake cmsis */\n",
        f"{root}/ex4_uart/MCU_Prj/Lib/CMSIS/Device/Include/system_ARMCM33.h": "/* fake */\n",
        f"{root}/ex4_uart/MCU_Prj/Lib/CMSIS/Device/Source/system_ARMCM33.c": "void SystemInit(void){}\n",
        f"{root}/ex4_uart/MCU_Prj/Lib/CMSIS/Device/StdPeriph_Driver/stdlib.c": "void x(void){}\n",
        f"{root}/ex4_uart/MCU_Prj/MDK/mergeBinFileAndProgram.bat": "@echo evil\n",
        f"{root}/ex4_uart/MCU_Prj/User/evil.bat": "@echo evil\n",
    }
    if include_wrapper:
        files[f"{root}/ex4_uart/FPGA_Prj/ipcore_dir/STAR_Processor/xsIP_STAR_Processor.v"] = (
            "module STAR_Processor(input CLK_IN, input RST_N, input UART0_RX, output UART0_TX, "
            "input SWD_CLK, inout SWD_IO);\n"
            "  STAR u_star (.CLK(CLK_IN), .FABRIC_CPU_RSTN(RST_N));\n"
            "endmodule\n"
        )
    if extra_entries:
        files.update(extra_entries)
    with ZipFile(path, "w") as zf:
        for name, content in files.items():
            if isinstance(content, bytes):
                zf.writestr(name, content)
            else:
                zf.writestr(name, content)
    return path
