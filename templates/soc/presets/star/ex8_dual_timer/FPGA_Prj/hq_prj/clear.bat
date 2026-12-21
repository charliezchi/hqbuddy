@echo off
setlocal enabledelayedexpansion
cd hq_run
rd /s /q "hq_temp"
del *.log

for /R %%F in (*) do (
    set "file=%%F"
    set "ext=%%~xF"
    :: Check that the file extension is not .bin
    if /i not "!ext!"==".bin" (
        echo Deleting: "%%F"
        del /f /q "%%F"
    )
)


