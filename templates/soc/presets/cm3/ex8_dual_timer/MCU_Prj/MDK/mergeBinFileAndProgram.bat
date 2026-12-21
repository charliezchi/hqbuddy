@echo off
set current_dir=%cd%
set baseDir=%current_dir:~0,-11%
set fpgaBinFile=FPGA_Prj\hq_prj\hq_run\hq_prj.bin
set CM33BinFile=MCU_Prj\MDK\dualtimer.bin
set fpgaAndCm3BinFile=FPGA_Prj\hq_prj\hq_run\hq_prj_dualtimer.bin

set fpgaBinFileDir="%baseDir%%fpgaBinFile%"
set cm3BinFileDir="%baseDir%%CM33BinFile%"
set fpgaAndCm3BinFileDir="%baseDir%%fpgaAndCm3BinFile%"

:: hqdnload installation directory
set HqDnLoadDir= D:\hqui\hqv3_xist_3.0.6_FT090925_win64\build\hqdnload


cd %HqDnLoadDir%

:: Merge the FPGA and CM33 bin files
cable.exe --merge %fpgaBinFileDir% --cm3file %cm3BinFileDir% --remap  "000"

:: Download the merged file
cable.exe --sealion  %fpgaAndCm3BinFileDir% --model SA30K --Burst

::pause
