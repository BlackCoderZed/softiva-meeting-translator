# Burmese recognition

This directory includes the Apache-2.0 [freococo Burmese ASR model](https://huggingface.co/freococo/myanmar_asr), exported to ONNX by [thura2](https://huggingface.co/thura2/freococo-myanmar-asr-onnx/tree/e5041e673745d9fcd62872710820c22d8ccb9307). The model and vocabulary are unchanged. See LICENSE.model. For verification, the original model card includes a public sample and its expected syllables.

The small native runner sends a 16 kHz mono waveform through the model. Python merges adjacent repeated frame IDs before removing blanks and joining the resulting Burmese syllables. It does not try to insert spaces or punctuation. No credentials, Python machine learning libraries or external services are used.

The executable loads the system's CPU ONNX Runtime, version 1.20 or later. Tested on Ubuntu 26.04 x86-64 with libonnxruntime1.23. The [C header](https://github.com/microsoft/onnxruntime/blob/v1.20.1/include/onnxruntime/core/session/onnxruntime_c_api.h) is from Microsoft, MIT license in LICENSE.ort. To rebuild in this directory on Linux with GCC, run

```sh
gcc -std=c11 -O2 -Wall -Wextra recognize.c -ldl -Wl,-rpath,'$ORIGIN' -o recognize
./recognize --check
```
