// Native bridge to the ONNX Runtime C API for the Burmese CTC model.
// Input: 16 kHz mono signed little-endian PCM. Output: frame IDs in decimal.
#include <dlfcn.h>
#include <stdio.h>
#include <stdint.h>
#include "onnxruntime_c_api.h"

#define CHECK(call) do { OrtStatus *err = api->call; if (err) { \
    fprintf(stderr, "%s\n", api->GetErrorMessage(err)); \
    api->ReleaseStatus(err); return 3; } } while (0)

static const OrtApi *load_api(void) {
    // Prefer the distribution's shared library. An optional private copy is
    // resolved through the executable's relative RUNPATH.
    void *lib = dlopen("libonnxruntime.so.1", RTLD_NOW|RTLD_LOCAL);
    if (!lib) lib = dlopen("libonnxruntime.so", RTLD_NOW|RTLD_LOCAL);
    for (int minor=32; !lib && minor>=20; --minor) {
        char name[64];
        snprintf(name,sizeof name,"libonnxruntime.so.1.%d",minor);
        lib = dlopen(name,RTLD_NOW|RTLD_LOCAL);
    }
    if (!lib) return NULL;
    const OrtApiBase *(*base)(void) = dlsym(lib,"OrtGetApiBase");
    return base ? base()->GetApi(ORT_API_VERSION) : NULL;
}

int main(int argc, char **argv) {
    const OrtApi *api=load_api();
    if (!api) { fputs("ONNX Runtime 1.20+ unavailable\n",stderr); return 2; }
    if (argc!=2) return 1;
    if (!strcmp(argv[1],"--check")) return 0;
    enum { LIMIT=16000*30 };
    static int16_t samples[LIMIT];
    static float floats[LIMIT];
    size_t n=fread(samples,sizeof(int16_t),LIMIT,stdin);
    if (!n || ferror(stdin) || fgetc(stdin)!=EOF) return 4;
    for (size_t i=0; i<n; ++i) floats[i]=samples[i]/32768.0f;
    OrtEnv *env=NULL;
    OrtSessionOptions *options=NULL;
    OrtSession *session=NULL;
    OrtAllocator *alloc=NULL;
    OrtMemoryInfo *memory=NULL;
    OrtValue *input=NULL,*output=NULL;
    OrtTensorTypeAndShapeInfo *info=NULL;
    char *name_in=NULL,*name_out=NULL;
    CHECK(CreateEnv(ORT_LOGGING_LEVEL_ERROR,"softiva",&env));
    CHECK(CreateSessionOptions(&options));
    CHECK(SetIntraOpNumThreads(options,2));
    CHECK(SetInterOpNumThreads(options,1));
    CHECK(CreateSession(env,argv[1],options,&session));
    CHECK(GetAllocatorWithDefaultOptions(&alloc));
    CHECK(SessionGetInputName(session,0,alloc,&name_in));
    CHECK(SessionGetOutputName(session,0,alloc,&name_out));
    CHECK(CreateCpuMemoryInfo(OrtArenaAllocator,OrtMemTypeDefault,&memory));
    int64_t shape[2]={1,(int64_t)n};
    CHECK(CreateTensorWithDataAsOrtValue(memory,floats,n*sizeof(float),shape,2,
                                        ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT,&input));
    const char *inputs[]={name_in},*outputs[]={name_out};
    const OrtValue *values[]={input};
    CHECK(Run(session,NULL,inputs,values,1,outputs,1,&output));
    CHECK(GetTensorTypeAndShape(output,&info));
    size_t count=0;
    ONNXTensorElementDataType type;
    CHECK(GetTensorShapeElementCount(info,&count));
    CHECK(GetTensorElementType(info,&type));
    if (count>8192 || (type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64 &&
                       type!=ONNX_TENSOR_ELEMENT_DATA_TYPE_INT32)) return 5;
    void *ids=NULL;
    CHECK(GetTensorMutableData(output,&ids));
    for (size_t i=0; i<count; ++i) {
        int64_t id = type==ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64 ?
                     ((int64_t*)ids)[i] : ((int32_t*)ids)[i];
        printf("%lld ",(long long)id);
    }
    puts("");
    api->ReleaseTensorTypeAndShapeInfo(info);
    api->ReleaseValue(output);
    api->ReleaseValue(input);
    api->ReleaseMemoryInfo(memory);
    alloc->Free(alloc,name_in);
    alloc->Free(alloc,name_out);
    api->ReleaseSession(session);
    api->ReleaseSessionOptions(options);
    api->ReleaseEnv(env);
    return 0;
}
