cmake_minimum_required(VERSION 3.22)
project(CompleteToneFeasibility LANGUAGES CXX)

include(CTest)
add_library(ct_feasibility_support INTERFACE)
target_include_directories(ct_feasibility_support INTERFACE "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_features(ct_feasibility_support INTERFACE cxx_std_20)

add_executable(ct_fixture_read tools/fixture_read.cpp)
target_link_libraries(ct_fixture_read PRIVATE ct_feasibility_support)
set_target_properties(ct_fixture_read PROPERTIES CXX_EXTENSIONS OFF)
target_compile_definitions(ct_fixture_read PRIVATE
    CT_COMPILER="${CMAKE_CXX_COMPILER_ID}-${CMAKE_CXX_COMPILER_VERSION}"
    CT_BUILD_CONFIG="$<CONFIG>")
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(ct_fixture_read PRIVATE -Wall -Wextra -Wpedantic)
endif()

if(BUILD_TESTING)
    find_package(Python3 3.8 REQUIRED COMPONENTS Interpreter)
    find_program(FFMPEG_EXECUTABLE NAMES ffmpeg REQUIRED)
    add_test(NAME feasibility_fixture_and_report
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_infrastructure.py"
                --ffmpeg "${FFMPEG_EXECUTABLE}" --reader "$<TARGET_FILE:ct_fixture_read>")
endif()

option(CT_FEASIBILITY_TAGLIB "Build the standalone TagLib 2.x evaluation" OFF)
if(CT_FEASIBILITY_TAGLIB)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(TAGLIB REQUIRED IMPORTED_TARGET taglib>=2.0.2)
    add_executable(ct_taglib_probe taglib/probe.cpp)
    target_link_libraries(ct_taglib_probe PRIVATE ct_feasibility_support PkgConfig::TAGLIB)
    set_target_properties(ct_taglib_probe PROPERTIES CXX_EXTENSIONS OFF)
    target_compile_definitions(ct_taglib_probe PRIVATE
        CT_COMPILER="${CMAKE_CXX_COMPILER_ID}-${CMAKE_CXX_COMPILER_VERSION}"
        CT_BUILD_CONFIG="$<CONFIG>")
    if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(ct_taglib_probe PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    add_executable(ct_taglib_native_probe taglib/native_probe.cpp)
    target_link_libraries(ct_taglib_native_probe PRIVATE ct_feasibility_support PkgConfig::TAGLIB)
    set_target_properties(ct_taglib_native_probe PROPERTIES CXX_EXTENSIONS OFF)
    if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
        target_compile_options(ct_taglib_native_probe PRIVATE -Wall -Wextra -Wpedantic)
    endif()
    option(CT_FEASIBILITY_EXPECT_EMPTY_PATCH "Assert experimental Xiph parser patch is active" OFF)
    option(CT_FEASIBILITY_EXPECT_CHECKED_IO "Assert the experimental checked I/O and padding patches are active" OFF)
    if(BUILD_TESTING)
        find_program(FFPROBE_EXECUTABLE NAMES ffprobe REQUIRED)
        add_test(NAME feasibility_taglib_integrity
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/taglib/evaluate.py"
                    --ffmpeg "${FFMPEG_EXECUTABLE}" --ffprobe "${FFPROBE_EXECUTABLE}"
                    --probe "$<TARGET_FILE:ct_taglib_probe>")
        set(advanced_flags)
        if(CT_FEASIBILITY_EXPECT_EMPTY_PATCH)
            list(APPEND advanced_flags --expect-empty-patched)
        endif()
        if(CT_FEASIBILITY_EXPECT_CHECKED_IO)
            list(APPEND advanced_flags --expect-checked-io)
            if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
                add_test(NAME feasibility_taglib_io_safety
                    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/taglib/io_safety.py"
                        --ffmpeg "${FFMPEG_EXECUTABLE}" --ffprobe "${FFPROBE_EXECUTABLE}"
                        --native "$<TARGET_FILE:ct_taglib_native_probe>")
                add_test(NAME feasibility_taglib_write_policy
                    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/taglib/write_policy.py"
                        --ffmpeg "${FFMPEG_EXECUTABLE}" --ffprobe "${FFPROBE_EXECUTABLE}"
                        --native "$<TARGET_FILE:ct_taglib_native_probe>")
            endif()
        endif()
        add_test(NAME feasibility_taglib_advanced
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/taglib/advanced.py"
                    --ffmpeg "${FFMPEG_EXECUTABLE}" --ffprobe "${FFPROBE_EXECUTABLE}"
                    --native "$<TARGET_FILE:ct_taglib_native_probe>" ${advanced_flags})
    endif()
endif()

option(CT_FEASIBILITY_ARTWORK "Build optional standalone artwork optimization experiment" OFF)
if(CT_FEASIBILITY_ARTWORK)
    add_subdirectory(artwork)
    if(BUILD_TESTING AND CT_FEASIBILITY_TAGLIB AND CT_FEASIBILITY_EXPECT_CHECKED_IO AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
        add_test(NAME feasibility_artwork_embedding
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/artwork/embedding.py"
                --probe "$<TARGET_FILE:ct_artwork_probe>"
                --native "$<TARGET_FILE:ct_taglib_native_probe>"
                --ffmpeg "${FFMPEG_EXECUTABLE}" --ffprobe "${FFPROBE_EXECUTABLE}")
    endif()
endif()

option(CT_FEASIBILITY_SQLITE "Build standalone pinned SQLite feasibility experiment" OFF)
if(CT_FEASIBILITY_SQLITE)
    add_subdirectory(sqlite)
endif()

option(CT_FEASIBILITY_DECODER "Build standalone FFmpeg decoding feasibility" OFF)
if(CT_FEASIBILITY_DECODER)
    add_subdirectory(decoder)
endif()
