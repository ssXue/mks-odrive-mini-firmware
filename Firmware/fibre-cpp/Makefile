
all:
	tup --no-environ-check build-local
	tup --no-environ-check build-wasm
	cp build-local/libfibre-* ../python/fibre/
	cp build-wasm/libfibre-* ../js/

.PHONY: macos-arm64
macos-arm64:
	mkdir -p build
	xcrun clang++ -std=c++17 -O2 -fPIC -dynamiclib -arch arm64 -mmacosx-version-min=11.0 \
		-DFIBRE_COMPILE -DFIBRE_ENABLE_SERVER=0 -DFIBRE_ENABLE_CLIENT=1 -DFIBRE_ALLOW_HEAP=1 \
		-DFIBRE_ENABLE_EVENT_LOOP=0 -DFIBRE_ENABLE_LIBUSB_BACKEND=1 \
		-DFIBRE_ENABLE_TCP_SERVER_BACKEND=0 -DFIBRE_ENABLE_TCP_CLIENT_BACKEND=0 \
		-DFIBRE_MAX_LOG_VERBOSITY=5 -DFIBRE_DEFAULT_LOG_VERBOSITY=2 \
		-Iinclude $(shell pkg-config --cflags libusb-1.0) \
		fibre.cpp channel_discoverer.cpp legacy_protocol.cpp legacy_object_client.cpp \
		platform_support/libusb_transport.cpp logging.cpp libfibre.cpp \
		$(shell pkg-config --libs libusb-1.0) -Wl,-install_name,@rpath/libfibre-macos-arm64.dylib \
		-o build/libfibre-macos-arm64.dylib
