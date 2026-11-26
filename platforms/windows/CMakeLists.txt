cmake_minimum_required(VERSION 3.16)
project(lhdc_win_backend C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

add_library(lhdc_win_backend STATIC
    src/lhdc_win_backend_stub.c
)

target_include_directories(lhdc_win_backend
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}/include
        ${CMAKE_CURRENT_SOURCE_DIR}/../../core/include
)
