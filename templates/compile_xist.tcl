# ===================================================================================
#                          COPYRIGHT NOTICE
# Copyright (c) 2025       XI'AN Intelligence Silicon Tech Co. Ltd.
# ALL RIGHTS RESERVED
# This confidential and proprietary software may be used only as authorized
# by a licensing agreement from XI'AN Intelligence Silicon Tech Co. Ltd. The entire
# notice above must be reproduced on all authorized copies and copies may
# only be made to the extent permitted by a licensing agreement from
# XI'AN Intelligence Silicon Tech Co. Ltd.
#
# XI'AN Intelligence Silicon Tech Co. Ltd.      TEL : +86-29-88860013
# XI'AN Software Park, XI'AN China              email: xist@isilicontek.com
# ZIP CODE 710075                               web  : http://www.xisilicontek.com
# ===================================================================================

# ===================================================================================
# Usage:
# 0. Make sure modelsim.ini in the Modelsim/QuestaSim root directory is not read-only
# 1. Copy compile_xist.tcl into %HQ%\build\common\sim\verilog\XIST
# 2. Open a terminal in the XIST directory (PowerShell recommended)
# 3. Run vsim -c -do .\compile_xist.tcl
# 4. The script automatically updates the XiST_* mappings in modelsim.ini in the Modelsim/QuestaSim root directory
# ===================================================================================

# ===================================================================================
# Description     : Automatically compile the XiST Modelsim/QuestaSim simulation libraries
#
# Author          : ZhangChi
# Created On      : 2026/8/7
# Revision        : 1.10.beta
#
# Revision History:
#   1.0.beta (2026/1/8)  ZhangChi
#       - Initial version; automatically compiles .v files under the seal/sealion directories
#   1.1.beta (2026/6/4)  ZhangChi
#       - Fixed library existence check logic: the original `lsearch -exact [vmap] $lib_name` failed to match
#         because vmap returns formatted text rather than a Tcl list, triggering ONERROR and exit.
#         Now uses `catch {vmap $lib_name}` to query a specific library and determines existence by return code.
#       - Updated usage instructions
#   1.2.beta (2026/6/17)  ZhangChi
#       - Skip instead of exit when a source directory is missing, improving compatibility
#   1.3.beta (2026/6/17)  ZhangChi
#       - Support ModelSim and QuestaSim
#       - Automatically update XiST mappings in modelsim.ini after compilation
#   1.4.beta (2026/8/6)  ZhangChi
#       - Extended compiled source file types to .v / .vp
#   1.5.beta (2026/8/7)  ZhangChi
#       - Added the +define+SIM macro to speed up DDRCTRL simulation
#   1.6.beta (2026/11/10) ZhangChi
#       - Independent libraries per device family: XiST_SEAL / XiST_SEALION / XiST_SHARK
#       - Fixed same-named modules with different contents (e.g. xsLUT4) overwriting each other within one library
#       - Old single-library XiST mapping is removed automatically (the old library directory is kept on disk and can be deleted manually)
#   1.7.beta (2026/11/10) ZhangChi
#       - seal/shark family libraries also compile shared UDT primitives from the sealion directory (xsDFF_K* etc. —
#         the seal simulation directory only has xsDFFSA_* variants, and missing shared models cause missing modules in netlist simulation)
#       - Compile order: shared (sealion) first, then family directories; family versions of same-named modules take effect
#   1.8.beta (2026/11/10) ZhangChi
#       - A single file compilation failure no longer aborts the whole library (e.g. shark xsMIPI_CTRL.v contains SystemVerilog
#         syntax and fails to compile as .v) — catch each file, retry with -sv on failure, and only skip and
#         summarize counts if that also fails
#   1.9.beta (2026/11/30)
#       - seal/shark no longer pre-compile the sealion directory; each family library uses only its own family source files
#       - Library compilation no longer adds the +define+SIM macro uniformly
#   1.10.beta (2026/11/30)
#       - Restored adding the +define+SIM macro uniformly for library compilation
# ===================================================================================

# -----------------------------
# 0. Exit immediately on error
# -----------------------------
onerror {quit -f}

# -----------------------------
# 1. Basic parameters: family directory -> library name (XiST_<UPPERCASE FAMILY NAME>)
# -----------------------------
set families {seal sealion shark}

# Each family library compiles only its own family directory, without mixing in shared sealion primitives.
set compile_order(seal) {seal}
set compile_order(sealion) {sealion}
set compile_order(shark) {shark}

# Directory containing this script (XIST)
set xist_dir [pwd]

# -----------------------------
# 2. Switch to the ModelSim/QuestaSim installation root directory
# -----------------------------
set ms_root [file dirname [file dirname [info nameofexecutable]]]
cd $ms_root
puts "Switched to ModelSim/QuestaSim root: $ms_root"

# -----------------------------
# 3. Remove the old single-library XiST mapping (pre-1.5 approach, replaced by per-family libraries)
# -----------------------------
set legacy_exists [catch {vmap XiST} legacy_msg]
if {$legacy_exists == 0} {
    puts "Legacy library XiST found, unmapping (old lib dir kept on disk)..."
    catch { vmap -del XiST }
}

# -----------------------------
# 4. Per family: delete and recreate if present, then create and compile
#    Note: any model compilation failure counts as a failure (do not silently skip and swallow errors).
#    The official entry point hqbuddy -simlib uses an equivalent strict Python/Tcl flow and writes a compile record.
# -----------------------------
set failed_count 0
set failed_files {}
foreach dir $families {
    set lib_name "XiST_[string toupper $dir]"
    set abs_dir [file join $xist_dir $dir]

    if {![file isdirectory $abs_dir]} {
        puts "WARNING: source directory not found, skip family: $abs_dir"
        continue
    }

    set lib_exists [catch {vmap $lib_name} vmap_msg]
    if {$lib_exists == 0} {
        puts "Library $lib_name exists, deleting..."
        catch { vmap -del $lib_name }
        catch { vdel -all -lib $lib_name }
    } else {
        puts "Library $lib_name does not exist yet."
    }

    puts "Creating library $lib_name"
    vlib $lib_name
    vmap $lib_name $lib_name

    foreach cdir $compile_order($dir) {
        set abs_dir [file join $xist_dir $cdir]

        if {![file isdirectory $abs_dir]} {
            puts "WARNING: source directory not found, skip: $abs_dir"
            continue
        }

        puts "Compiling directory: $abs_dir"

        set vfiles [glob -nocomplain "$abs_dir/*.v" "$abs_dir/*.vp"]

        if {[llength $vfiles] == 0} {
            puts "WARNING: no .v/.vp files found in $abs_dir"
        }

        foreach vfile $vfiles {
            puts "  vlog $vfile"
            if {[catch {vlog +define+SIM -work $lib_name $vfile} err]} {
                # Since FT110526 some models (e.g. shark xsMIPI_CTRL.v) contain SystemVerilog
                # syntax; if compiling as .v fails, retry with -sv
                if {[catch {vlog +define+SIM -sv -work $lib_name $vfile} err2]} {
                    puts "SIMLIB_FAILED_FILE $vfile"
                    puts "    $err2"
                    lappend failed_files $vfile
                    incr failed_count
                } else {
                    puts "  compiled with -sv (SystemVerilog syntax)"
                }
            }
        }
    }
}

if {$failed_count > 0} {
    puts "ERROR: $failed_count file(s) failed to compile: $failed_files"
    error "XiST simulation library compilation failed"
}

puts "XiST family libraries compilation completed (XiST_SEAL / XiST_SEALION / XiST_SHARK)."

# -----------------------------
# 5. Update XiST_* mappings in modelsim.ini
# -----------------------------
set ini_path [file join $ms_root "modelsim.ini"]

if {![file exists $ini_path]} {
    puts "WARNING: modelsim.ini not found at $ini_path"
    puts "Please add the following lines manually:"
    puts "  XiST_SEAL = \$MODEL_TECH/../XiST_SEAL"
    puts "  XiST_SEALION = \$MODEL_TECH/../XiST_SEALION"
    puts "  XiST_SHARK = \$MODEL_TECH/../XiST_SHARK"
} else {
    # Check if file is read-only on Windows
    if {$tcl_platform(platform) == "windows"} {
        set attrs [file attributes $ini_path]
        set is_readonly 0
        foreach attr $attrs {
            if {[lindex $attr 0] == "-readonly" && [lindex $attr 1] == 1} {
                set is_readonly 1
                break
            }
        }
        if {$is_readonly} {
            puts "WARNING: modelsim.ini is read-only: $ini_path"
            puts "Please remove the read-only attribute and re-run, or add manually:"
            puts "  XiST_SEAL = \$MODEL_TECH/../XiST_SEAL"
            puts "  XiST_SEALION = \$MODEL_TECH/../XiST_SEALION"
            puts "  XiST_SHARK = \$MODEL_TECH/../XiST_SHARK"
        } else {
            set in_fp [open $ini_path r]
            set content [read $in_fp]
            close $in_fp

            # Remove the old single-library XiST mapping if present
            set content [regsub -line {^XiST\s*=.*$\n?} $content ""]

            # Per family: replace if present, otherwise insert after the [Library] section header
            foreach dir $families {
                set lib_name "XiST_[string toupper $dir]"
                set mapping "$lib_name = \$MODEL_TECH/../$lib_name"

                if {[regexp -line "^$lib_name\\s*=.*\$" $content]} {
                    set content [regsub -line "^$lib_name\\s*=.*\$" $content $mapping]
                    puts "Updated modelsim.ini: $mapping"
                } elseif {[regexp -line {^\[Library\]\s*$} $content]} {
                    set content [regsub -line {^\[Library\]\s*$} $content "\[Library\]\n$mapping"]
                    puts "Updated modelsim.ini: $mapping"
                } else {
                    # No [Library] section: append to the end of the file (add the section header only for the first family)
                    if {$dir eq "seal"} {
                        set in_fp [open $ini_path a]
                        puts $in_fp ""
                        puts $in_fp "\[Library\]"
                        puts $in_fp $mapping
                        close $in_fp
                        set in_fp [open $ini_path r]
                        set content [read $in_fp]
                        close $in_fp
                    } else {
                        set in_fp [open $ini_path a]
                        puts $in_fp $mapping
                        close $in_fp
                    }
                    puts "Updated modelsim.ini: $mapping"
                }
            }

            set in_fp [open $ini_path w]
            puts -nonewline $in_fp $content
            close $in_fp
        }
    }
}

# -----------------------------
# 6. Batch mode exit
# -----------------------------
quit
