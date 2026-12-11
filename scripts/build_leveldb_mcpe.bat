@echo off
rem 1.0.42: build build_out\leveldb\leveldb_mcpe.dll -- Mojang's LevelDB
rem fork, for reading/writing ~local_player in a Bedrock world's db\.
rem Needs: git, cmake, Visual Studio C++ (all on the GitHub windows
rem runner), and python for the two patches below.
rem
rem Why not pip install amulet-leveldb? Researched 2026-12-11: current
rem wheels are CPython 3.14 only (1.1.1; CI is 3.12, whose last wheel is
rem 1.0.7), and that wrapper's Amulet Team License 1.0.0 is PolyForm
rem Shield + Noncommercial (noncommercial / noncompete). Wockcraft is
rem GPL-3.0 and a Minecraft world editor, so it cannot bundle it.
rem The database itself is BSD-3-Clause, so we build that and talk to
rem its C API with ctypes (engine\leveldb_player.py). No Python-version
rem wheel is involved. See CREDITS.md.
rem
rem Pinned: Amulet-Team/leveldb-mcpe 4846fc72c7eda860b1bcf6efc58920a9273da928
rem (Mojang leveldb-mcpe fork, BSD-3-Clause) + madler/zlib v1.3.1
rem (zlib License), zlib static, MSVC runtime static, so the DLL needs
rem no VC redistributable on the user's PC.
rem
rem Two patches, applied to the fresh clone and nowhere else:
rem  1. leveldb-mcpe CMakeLists: comment out find_package(ZLIB REQUIRED).
rem     Upstream already links a "zlibstatic" target it expects a parent
rem     project to provide; our wrapper below provides it (and the
rem     include dirs), so find_package would only fail on a clean runner.
rem  2. db\c.cc: leveldb_options_set_compression(4) also registers the
rem     old ID-2 ZlibCompressor as a reader. Upstream's C API registers
rem     only the writer, so a world still holding ID-2 zlib blocks would
rem     refuse to read. Mojang's mcpe_sample_setup.cpp registers raw
rem     first, zlib second -- exactly this. Writing stays ID-4 raw.
rem
rem The C API in leveldb\c.h carries no dllexport, so a .def file lists
rem the C functions engine\leveldb_player.py calls.
setlocal
cd /d "%~dp0.."
set ROOT=%CD%
set OUT=%ROOT%\build_out\leveldb
set SRC=%OUT%\src
set LEVELDB_COMMIT=4846fc72c7eda860b1bcf6efc58920a9273da928
where git >nul 2>nul || (echo BUILD FAILED: git not found, needed for leveldb-mcpe & exit /b 1)
where cmake >nul 2>nul || (echo BUILD FAILED: cmake not found, needed for leveldb-mcpe & exit /b 1)
if exist "%SRC%" rmdir /s /q "%SRC%"
mkdir "%SRC%" || exit /b 1
git clone --quiet https://github.com/Amulet-Team/leveldb-mcpe "%SRC%\leveldb-mcpe" || exit /b 1
git -C "%SRC%\leveldb-mcpe" checkout --quiet %LEVELDB_COMMIT% || exit /b 1
git clone --quiet --depth 1 --branch v1.3.1 https://github.com/madler/zlib "%SRC%\zlib" || exit /b 1
python -c "import pathlib; p=pathlib.Path(r'%SRC%\leveldb-mcpe\CMakeLists.txt'); s=p.read_text(); assert 'find_package(ZLIB REQUIRED)' in s, 'upstream CMakeLists changed'; p.write_text(s.replace('find_package(ZLIB REQUIRED)','# ZLIB provided by the Wockcraft wrapper (zlibstatic target)'))" || exit /b 1
python -c "import pathlib; p=pathlib.Path(r'%SRC%\leveldb-mcpe\db\c.cc'); s=p.read_text(); old='      opt->rep.compressors[0] = new leveldb::ZlibCompressorRaw();'; assert old in s, 'upstream c.cc changed'; p.write_text(s.replace(old, old + chr(10) + '      opt->rep.compressors[1] = new leveldb::ZlibCompressor();  // Wockcraft: read old ID-2 blocks too'))" || exit /b 1
> "%SRC%\CMakeLists.txt" echo cmake_minimum_required(VERSION 3.15)
>>"%SRC%\CMakeLists.txt" echo project(wockcraft_leveldb_mcpe C CXX)
>>"%SRC%\CMakeLists.txt" echo set(CMAKE_POSITION_INDEPENDENT_CODE ON)
>>"%SRC%\CMakeLists.txt" echo if(MSVC)
>>"%SRC%\CMakeLists.txt" echo   set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")
>>"%SRC%\CMakeLists.txt" echo endif()
>>"%SRC%\CMakeLists.txt" echo set(ZLIB_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
>>"%SRC%\CMakeLists.txt" echo set(SKIP_INSTALL_ALL ON CACHE BOOL "" FORCE)
>>"%SRC%\CMakeLists.txt" echo add_subdirectory(zlib)
>>"%SRC%\CMakeLists.txt" echo set(ZLIB_INCLUDE_DIRS "${CMAKE_CURRENT_SOURCE_DIR}/zlib" "${CMAKE_CURRENT_BINARY_DIR}/zlib")
>>"%SRC%\CMakeLists.txt" echo add_subdirectory(leveldb-mcpe)
>>"%SRC%\CMakeLists.txt" echo if(WIN32)
>>"%SRC%\CMakeLists.txt" echo   target_sources(leveldb_mcpe PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/leveldb_mcpe.def")
>>"%SRC%\CMakeLists.txt" echo endif()
> "%SRC%\leveldb_mcpe.def" echo LIBRARY leveldb_mcpe
>>"%SRC%\leveldb_mcpe.def" echo EXPORTS
for %%F in (leveldb_options_create leveldb_options_destroy leveldb_options_set_compression leveldb_options_set_create_if_missing leveldb_options_set_paranoid_checks leveldb_open leveldb_close leveldb_get leveldb_put leveldb_compact_range leveldb_create_iterator leveldb_iter_destroy leveldb_iter_valid leveldb_iter_seek_to_first leveldb_iter_next leveldb_iter_key leveldb_iter_value leveldb_iter_get_error leveldb_readoptions_create leveldb_readoptions_destroy leveldb_readoptions_set_verify_checksums leveldb_writeoptions_create leveldb_writeoptions_destroy leveldb_writeoptions_set_sync leveldb_free) do >>"%SRC%\leveldb_mcpe.def" echo   %%F
cmake -S "%SRC%" -B "%SRC%\build" -A x64 -DCMAKE_BUILD_TYPE=Release || exit /b 1
cmake --build "%SRC%\build" --config Release --target leveldb_mcpe --parallel || exit /b 1
if not exist "%SRC%\build\leveldb-mcpe\Release\leveldb_mcpe.dll" (
  echo BUILD FAILED: leveldb_mcpe.dll was not produced
  exit /b 1
)
copy /y "%SRC%\build\leveldb-mcpe\Release\leveldb_mcpe.dll" "%OUT%\leveldb_mcpe.dll" >nul || exit /b 1
copy /y "%SRC%\leveldb-mcpe\LICENSE" "%OUT%\LEVELDB-MCPE-LICENSE.txt" >nul || exit /b 1
copy /y "%SRC%\zlib\LICENSE" "%OUT%\ZLIB-LICENSE.txt" >nul || exit /b 1
rem Prove it here, not on the user's PC: load the DLL through the real
rem engine module and run the native round-trip tests against it.
set WOCKCRAFT_LEVELDB_MCPE=%OUT%\leveldb_mcpe.dll
python -c "import sys; sys.path.insert(0, r'%ROOT%'); from engine import leveldb_player as L; a=L.availability(); print(a); assert a['available'], a['detail']" || exit /b 1
echo Built %OUT%\leveldb_mcpe.dll (leveldb-mcpe %LEVELDB_COMMIT%, zlib v1.3.1, static runtime).
endlocal
