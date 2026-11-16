#include <jni.h>
#include <android/log.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include "frontend.h"
#include "gpu2d.h"
#include "io.h"
#include "scheduler.h"
#include "spu.h"

int nds_android_main(int argc, char** argv);
bool nds_android_debug_pump_start(uint16_t) { return true; }
void nds_android_debug_pump_stop() {}

namespace {
std::atomic<bool> stopped{false};
std::atomic<bool> paused{true};
std::mutex state_mutex;
std::condition_variable state_changed;
struct Input { int mask, x, y; bool down; };
std::deque<Input> inputs;
Input latest{0xfff, 0, 0, false};
JNIEnv* env = nullptr; // used only by the runner's own Java thread
jobject display = nullptr;
jmethodID on_frame = nullptr;

void take_input(int& held) {
    std::lock_guard<std::mutex> lock(state_mutex);
    if (!inputs.empty()) {
        const Input next = inputs.front();
        // A quick stylus tap must be visible to the guest for two frames.
        if (!latest.down || next.down || held >= 2) {
            inputs.pop_front();
            if (!latest.down && next.down) held = 0;
            latest = next;
        }
    }
    nds_set_key_mask(static_cast<uint32_t>(latest.mask));
    nds_set_touch(static_cast<uint16_t>(std::clamp(latest.x, 0, 255)),
                  static_cast<uint16_t>(std::clamp(latest.y, 0, 191)), latest.down);
    if (latest.down) ++held;
}
}

int nds_run_interactive_frontend(const NdsFrontendOptions&) {
    constexpr uint64_t cycles = 2130ull * 263ull;
    constexpr auto frame_duration = std::chrono::nanoseconds(16715100);
    auto deadline = std::chrono::steady_clock::now();
    jintArray top = env->NewIntArray(256 * 192);
    jintArray bottom = env->NewIntArray(256 * 192);
    jshortArray audio = env->NewShortArray(2048);
    if (!top || !bottom || !audio) return 1;
    int16_t samples[2048];
    int held = 0;
    bool flushed = false;
    while (!stopped.load()) {
        if (paused.load()) {
            if (!flushed) {
                nds_set_touch(0, 0, false);
                nds_set_key_mask(0xfff);
                nds_io_flush_cartridge_save();
                flushed = true;
            }
            std::unique_lock<std::mutex> lock(state_mutex);
            state_changed.wait(lock, [] { return stopped.load() || !paused.load(); });
            deadline = std::chrono::steady_clock::now();
            continue;
        }
        flushed = false;
        take_input(held);
        const uint64_t now = scheduler_system_timestamp();
        const uint64_t end = (now / cycles + 1) * cycles;
        while (!stopped.load() && !paused.load() && scheduler_system_timestamp() < end &&
               !(scheduler_cpu_terminal_halted(0) && scheduler_cpu_terminal_halted(1))) {
            scheduler_run_round();
        }
        if (nds_powered_off() || (scheduler_cpu_terminal_halted(0) && scheduler_cpu_terminal_halted(1))) break;
        if (paused.load() || stopped.load()) continue;
        const uint32_t* a = nds_gpu2d_framebuffer(0);
        const uint32_t* b = nds_gpu2d_framebuffer(1);
        if (a && b) {
            env->SetIntArrayRegion(top, 0, 256 * 192, reinterpret_cast<const jint*>(a));
            env->SetIntArrayRegion(bottom, 0, 256 * 192, reinterpret_cast<const jint*>(b));
            const uint32_t count = nds_spu_read_output(samples, 1024);
            if (count) env->SetShortArrayRegion(audio, 0, count * 2, samples);
            env->CallVoidMethod(display, on_frame, top, bottom, audio, static_cast<jint>(count * 2));
            if (env->ExceptionCheck()) { env->ExceptionDescribe(); env->ExceptionClear(); return 1; }
        }
        deadline += frame_duration;
        auto clock = std::chrono::steady_clock::now();
        if (deadline > clock) std::this_thread::sleep_until(deadline);
        else if (clock - deadline > frame_duration * 3) deadline = clock;
    }
    env->DeleteLocalRef(top);
    env->DeleteLocalRef(bottom);
    env->DeleteLocalRef(audio);
    return 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_org_ndsrecomp_sxw_MainActivity_nativeRun(JNIEnv* e, jclass, jstring path, jobject view) {
    const char* raw = e->GetStringUTFChars(path, nullptr);
    if (!raw) return 1;
    std::string dir(raw);
    e->ReleaseStringUTFChars(path, raw);
    env = e;
    display = view;
    on_frame = e->GetMethodID(e->GetObjectClass(view), "onNativeFrame", "([I[I[SI)V");
    if (!on_frame) return 1;
    std::vector<std::string> args = {"sxw", dir, "--interactive", "--freebios", "--generated-firmware",
        "--boot", "direct", "--rtc-host", "--network", "off", "--rom", dir + "/game.nds",
        "--save-path", dir + "/game.sav", "--config", dir + "/game.toml"};
    std::vector<char*> argv;
    for (auto& a : args) argv.push_back(a.data());
    const int rc = nds_android_main(static_cast<int>(argv.size()), argv.data());
    env = nullptr;
    display = nullptr;
    return rc;
}

extern "C" JNIEXPORT void JNICALL
Java_org_ndsrecomp_sxw_MainActivity_nativePrepare(JNIEnv*, jclass) {
    std::lock_guard<std::mutex> lock(state_mutex);
    inputs.clear();
    latest = {0xfff, 0, 0, false};
    stopped.store(false);
}

extern "C" JNIEXPORT void JNICALL
Java_org_ndsrecomp_sxw_MainActivity_nativePause(JNIEnv*, jclass, jboolean value) {
    paused.store(value);
    if (value) {
        std::lock_guard<std::mutex> lock(state_mutex);
        inputs.clear();
        latest = {0xfff, 0, 0, false};
    }
    state_changed.notify_all();
}

extern "C" JNIEXPORT void JNICALL
Java_org_ndsrecomp_sxw_MainActivity_nativeStop(JNIEnv*, jclass) {
    stopped.store(true);
    state_changed.notify_all();
}

extern "C" JNIEXPORT void JNICALL
Java_org_ndsrecomp_sxw_EmulationView_nativeInput(JNIEnv*, jclass, jint mask, jint x, jint y, jboolean down) {
    std::lock_guard<std::mutex> lock(state_mutex);
    Input next{mask & 0xfff, x, y, down != 0};
    // Coalesce pointer motion, never button or pen transitions.
    if (!inputs.empty() && inputs.back().mask == next.mask && inputs.back().down == next.down)
        inputs.back() = next;
    else if (inputs.size() < 128) inputs.push_back(next);
    else { inputs.clear(); inputs.push_back(next); }
}
