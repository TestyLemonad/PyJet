cmake_minimum_required(VERSION 3.15)

# The project version comes from version.txt so CMake consumers (and any
# generated package metadata) agree with setup.py, the PlatformIO/Arduino/IDF
# manifests and the Python fallback. A missing or unparsable file must not
# break embedded builds, so fall back to 0.0.0 and let the version-sync
# workflow flag the drift. [.] is used instead of \. so the pattern needs no
# escaping: CMake regexes are processed once for escapes before matching.
set(PYJET_VERSION "0.0.0")
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/version.txt")
    file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/version.txt" PYJET_VERSION_LINE LIMIT_COUNT 1)
    string(STRIP "${PYJET_VERSION_LINE}" PYJET_VERSION_LINE)
    if(PYJET_VERSION_LINE MATCHES "^v?([0-9]+[.][0-9]+[.][0-9]+)")
        # CMAKE_MATCH_1 drops any pre-release/build suffix that project() would
        # reject, keeping the numeric major.minor.patch.
        set(PYJET_VERSION "${CMAKE_MATCH_1}")
    else()
        message(WARNING "version.txt does not hold a version like v0.3.2; using ${PYJET_VERSION}")
    endif()
endif()

project(pyjet VERSION "${PYJET_VERSION}" LANGUAGES CXX C)

# --- Option 1: ESP-IDF component (embedded Jet, no Python bindings) ---
if(COMMAND idf_component_register)

    idf_component_register(
        SRC_DIRS "src"
        EXCLUDE_SRCS
            "src/python_bindings.cpp"
            "src/Example.cpp"
            "src/Sample.cpp"
        INCLUDE_DIRS "src"
        PRIV_INCLUDE_DIRS "src/desktop"
    )

    target_compile_features(${COMPONENT_LIB} PUBLIC cxx_std_17)

# --- Option 2: PyJet Python extension for desktop ---
else()

    set(CMAKE_CXX_STANDARD 17)
    set(CMAKE_CXX_STANDARD_REQUIRED ON)

    find_package(pybind11 CONFIG REQUIRED)
    find_package(Threads REQUIRED)

    file(GLOB_RECURSE PYJET_SOURCES
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp"
        "${CMAKE_CURRENT_SOURCE_DIR}/src/*.c"
    )

    pybind11_add_module(_pyjet ${PYJET_SOURCES})

    # The Python frontend uses a full-resolution, lit, depth-buffered config.
    # It must come before src/ and src/desktop so quote-includes resolve to
    # the Python configuration rather than the embedded template.
    target_include_directories(_pyjet PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/src/pyjet_config
        ${CMAKE_CURRENT_SOURCE_DIR}/src
    )

    target_compile_features(_pyjet PRIVATE cxx_std_17)
    target_link_libraries(_pyjet PRIVATE Threads::Threads)

    install(TARGETS _pyjet
        LIBRARY DESTINATION pyjet3d
        RUNTIME DESTINATION pyjet3d
        ARCHIVE DESTINATION pyjet3d
    )

endif()
