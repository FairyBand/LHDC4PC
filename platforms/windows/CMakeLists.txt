cmake_minimum_required(VERSION 3.16)
project(lhdc_win_backend C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

set(LHDC_LIBS_DIR "" CACHE PATH "Directory containing extracted liblhdcv5*.so and liblhdc*.so for Native AOT")

set(LHDC_WIN_SOURCES src/lhdc_win_backend_stub.c)
set(LHDC_WIN_INCLUDES
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${CMAKE_CURRENT_SOURCE_DIR}/../../core/include
)
set(LHDC_WIN_DEFS)

if(LHDC_LIBS_DIR AND EXISTS "${LHDC_LIBS_DIR}/liblhdcv5.so")
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(AOT_SCRIPT "${CMAKE_CURRENT_SOURCE_DIR}/../../tools/aot_recompiler/arm64_to_c.py")
    set(V5_AOT_C "${CMAKE_CURRENT_BINARY_DIR}/lhdcv5_aot.c")
    set(V3_AOT_C "${CMAKE_CURRENT_BINARY_DIR}/lhdcv3_aot.c")

    add_custom_command(
        OUTPUT "${V5_AOT_C}"
        COMMAND "${Python3_EXECUTABLE}" "${AOT_SCRIPT}" --prefix lhdcv5 --out "${V5_AOT_C}"
                "${LHDC_LIBS_DIR}/liblhdcv5.so" "${LHDC_LIBS_DIR}/liblhdcv5BT_enc.so"
        DEPENDS "${AOT_SCRIPT}" "${LHDC_LIBS_DIR}/liblhdcv5.so" "${LHDC_LIBS_DIR}/liblhdcv5BT_enc.so"
        COMMENT "Recompiling ARM64 LHDC V5 libraries to portable C11..."
    )
    add_custom_command(
        OUTPUT "${V3_AOT_C}"
        COMMAND "${Python3_EXECUTABLE}" "${AOT_SCRIPT}" --prefix lhdcv3 --out "${V3_AOT_C}"
                "${LHDC_LIBS_DIR}/liblhdc.so" "${LHDC_LIBS_DIR}/liblhdcBT_enc.so"
        DEPENDS "${AOT_SCRIPT}" "${LHDC_LIBS_DIR}/liblhdc.so" "${LHDC_LIBS_DIR}/liblhdcBT_enc.so"
        COMMENT "Recompiling ARM64 LHDC V3/V4 libraries to portable C11..."
    )

    list(APPEND LHDC_WIN_SOURCES
        "${V5_AOT_C}"
        "${V3_AOT_C}"
        "${CMAKE_CURRENT_SOURCE_DIR}/../../backends/native-aot/src/lhdc_native_backend.c"
    )
    list(APPEND LHDC_WIN_INCLUDES "${CMAKE_CURRENT_SOURCE_DIR}/../../backends/native-aot/include")
    list(APPEND LHDC_WIN_DEFS LHDC_WIN_HAS_NATIVE_AOT)
endif()

add_library(lhdc_win_backend STATIC ${LHDC_WIN_SOURCES})
target_include_directories(lhdc_win_backend PUBLIC ${LHDC_WIN_INCLUDES})
target_compile_definitions(lhdc_win_backend PUBLIC ${LHDC_WIN_DEFS})

if(MSVC)
    target_compile_options(lhdc_win_backend PRIVATE /W3 /wd4101 /wd4102)
else()
    target_compile_options(lhdc_win_backend PRIVATE -fno-strict-aliasing -Wno-unused-label -Wno-unused-variable)
    if(NOT WIN32)
        target_link_libraries(lhdc_win_backend PUBLIC m)
    endif()
endif()
