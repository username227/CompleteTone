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
