cmake_minimum_required(VERSION 3.20)
project(nexusjudge_engine LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE RelWithDebInfo)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Werror=return-type)

enable_testing()

add_executable(nj-run src/main.cpp src/sandbox.cpp)
# Put the binary at build/nj-run regardless of generator, where nexus/judge.py looks for it.
set_target_properties(nj-run PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR})

# Test-only build whose mask target doesn't exist, so the child's "mount mask" step always fails. Used by
# tests/test_isolation.py to prove a failed isolation step reports ENGINE_ERROR and never execs.
add_executable(nj-run-badmask src/main.cpp src/sandbox.cpp)
target_compile_definitions(nj-run-badmask PRIVATE NJ_MASK_PATH="/nonexistent/nj-run-mask")
set_target_properties(nj-run-badmask PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR})

# Smoke tests that need no root. Full status coverage (needs sudo) lives in tests/test_engine.py.
add_test(NAME usage_error COMMAND nj-run --exe /bin/true)
set_tests_properties(usage_error PROPERTIES
  PASS_REGULAR_EXPRESSION "\"status\":\"ENGINE_ERROR\".*required")

add_test(NAME bad_number COMMAND nj-run --exe /bin/true --stdin /dev/null --stdout /dev/null
  --stderr /dev/null --cpu-ms abc --wall-ms 1 --mem-mb 1 --out-mb 1 --procs 1)
set_tests_properties(bad_number PROPERTIES
  PASS_REGULAR_EXPRESSION "\"status\":\"ENGINE_ERROR\".*bad value for --cpu-ms")

add_test(NAME requires_root COMMAND nj-run --exe /bin/true --stdin /dev/null --stdout /dev/null
  --stderr /dev/null --cpu-ms 1000 --wall-ms 1000 --mem-mb 64 --out-mb 1 --procs 1)
set_tests_properties(requires_root PROPERTIES
  PASS_REGULAR_EXPRESSION "\"status\":\"ENGINE_ERROR\".*must run as root")
