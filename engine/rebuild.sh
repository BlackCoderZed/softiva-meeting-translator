#!/bin/sh
# Optional rebuild on a different CPU. The target remains untouched until the build succeeds.
set -eu
here=$(dirname "$(readlink -f "$0")")
build=$(mktemp -d)
echo "Build directory is $build"
cd "$build"
wget -O src.tar.gz https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v1.8.2
echo 'bcee25589bb8052d9e155369f6759a05729a2022d2a8085c1aa4345108523077  src.tar.gz' | sha256sum -c -
tar -xzf src.tar.gz
cd whisper.cpp-1.8.2
# Use the requested clip context during language identification as well.
sed -i '/const auto lang_id = whisper_lang_auto_detect_with_state/i\        if (params.audio_ctx > 0 \&\& params.audio_ctx <= whisper_n_audio_ctx(ctx)) state->exp_n_audio_ctx = params.audio_ctx;' src/whisper.cpp
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
 -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF -DGGML_NATIVE=ON \
 -DGGML_OPENMP=OFF -DWHISPER_CURL=OFF
cmake --build build --target whisper-cli -j 2
strip build/bin/whisper-cli
install -m 755 build/bin/whisper-cli "$here/whisper-cli"
