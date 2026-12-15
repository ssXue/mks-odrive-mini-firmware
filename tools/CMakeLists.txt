cmake_minimum_required(VERSION 3.19)
project(odrive_eha LANGUAGES CXX)

# Build only the desktop USB client. There is no Python extension ABI.
get_filename_component(fibre "${CMAKE_CURRENT_SOURCE_DIR}/../Firmware/fibre-cpp" ABSOLUTE)
add_library(odrive_eha_fibre SHARED
    "${fibre}/fibre.cpp"
    "${fibre}/channel_discoverer.cpp"
    "${fibre}/legacy_protocol.cpp"
    "${fibre}/legacy_object_client.cpp"
    "${fibre}/platform_support/libusb_transport.cpp"
    "${fibre}/logging.cpp"
    "${fibre}/libfibre.cpp")
set_target_properties(odrive_eha_fibre PROPERTIES PREFIX "" CXX_VISIBILITY_PRESET hidden)
target_compile_features(odrive_eha_fibre PRIVATE cxx_std_17)
# Fibre stores __FILE__ in a 64-character compile-time string.
target_compile_options(odrive_eha_fibre PRIVATE "-ffile-prefix-map=${fibre}=.")
target_include_directories(odrive_eha_fibre PRIVATE "${fibre}/include")
target_compile_definitions(odrive_eha_fibre PRIVATE
    FIBRE_COMPILE FIBRE_ENABLE_SERVER=0 FIBRE_ENABLE_CLIENT=1 FIBRE_ALLOW_HEAP=1
    FIBRE_ENABLE_EVENT_LOOP=0 FIBRE_ENABLE_LIBUSB_BACKEND=1
    FIBRE_ENABLE_TCP_SERVER_BACKEND=0 FIBRE_ENABLE_TCP_CLIENT_BACKEND=0
    FIBRE_MAX_LOG_VERBOSITY=5 FIBRE_DEFAULT_LOG_VERBOSITY=2)
find_package(Threads REQUIRED)
find_path(USB_INCLUDE_DIR libusb.h PATH_SUFFIXES libusb-1.0 REQUIRED)
find_library(USB_LIBRARY NAMES usb-1.0 libusb-1.0 REQUIRED)
target_include_directories(odrive_eha_fibre PRIVATE "${USB_INCLUDE_DIR}")
target_link_libraries(odrive_eha_fibre PRIVATE "${USB_LIBRARY}" Threads::Threads)
if(MINGW)
    target_link_options(odrive_eha_fibre PRIVATE -static-libgcc -static-libstdc++)
    target_link_libraries(odrive_eha_fibre PRIVATE -Wl,-Bstatic stdc++ winpthread -Wl,-Bdynamic)
elseif(APPLE)
    # Homebrew embeds the build machine's absolute path in the load command.
    execute_process(COMMAND otool -D "${USB_LIBRARY}" OUTPUT_VARIABLE usb_id
                    OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
    string(REGEX REPLACE "^[^\n]*\n" "" usb_id "${usb_id}")
    add_custom_command(TARGET odrive_eha_fibre POST_BUILD
        COMMAND install_name_tool -change "${usb_id}"
            "@loader_path/../../../libusb_package/libusb-1.0.dylib" "$<TARGET_FILE:odrive_eha_fibre>"
        COMMAND codesign --force --sign - "$<TARGET_FILE:odrive_eha_fibre>"
        VERBATIM)
endif()
install(TARGETS odrive_eha_fibre DESTINATION odrive_eha/pyfibre/fibre)
