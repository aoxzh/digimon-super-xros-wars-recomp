/*
 * Digimon Super Xros Wars Recomp - Windows launcher.
 *
 * First start: ask for the player's own ROM, copy it to rom\SXW.nds, run the
 * bundled build (kit\python + kit\port\tools\build_game.py) with a progress
 * window, then start the game. Later starts go straight to the game.
 *
 *   "Digimon Super Xros Wars Recomp.exe" [--rebuild] [--android] [path\to\rom.nds] [runner args...]
 *
 * --android builds android\DigimonSuperXrosWarsRecomp.apk for the player's own
 * phone instead of starting the game ("Build Android APK.cmd" passes it).
 *
 * Folder layout next to this exe:
 *   kit\   bundled toolchain and sources (shipped)
 *   rom\   your ROM copy            (created; never share)
 *   game\  the built game           (created; never share)
 *   save\  cartridge save, settings, save states
 *
 * Build: x86_64-w64-mingw32-clang -O2 -municode -mwindows launcher.c launcher.res
 *        -lcomctl32 -lcomdlg32 -lshell32 -o "Digimon Super Xros Wars Recomp.exe"
 * MIT License - see LICENSE.
 */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0A00
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <commctrl.h>
#include <commdlg.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define APP_TITLE L"Digimon Super Xros Wars Recomp"
#define WM_BUILD_LINE (WM_APP + 1)
#define WM_BUILD_DONE (WM_APP + 2)
#define IDC_STATUS 101
#define IDC_BAR 102
#define IDC_TIME 103
#define IDC_CANCEL 104
#define ID_TIMER 1

static wchar_t g_base[MAX_PATH], g_kit[MAX_PATH], g_game[MAX_PATH];
static wchar_t g_rom[MAX_PATH], g_save[MAX_PATH];
static HWND g_wnd, g_status, g_bar, g_time;
static HANDLE g_job, g_proc, g_pipe;
static DWORD g_started;
static DWORD g_exit_code = 1;
static wchar_t g_error[1024];
static BOOL g_cancelled;
static HFONT g_font;

static void join(wchar_t *out, const wchar_t *a, const wchar_t *b) {
    swprintf(out, MAX_PATH, L"%ls\\%ls", a, b);
}

static BOOL file_exists(const wchar_t *path) {
    DWORD a = GetFileAttributesW(path);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static void error_box(const wchar_t *text) {
    MessageBoxW(g_wnd, text, APP_TITLE, MB_OK | MB_ICONERROR);
}

/* Reads a small text file into a NUL-terminated narrow buffer (caller frees). */
static char *read_small(const wchar_t *path) {
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return NULL;
    DWORD size = GetFileSize(f, NULL), got = 0;
    if (size == INVALID_FILE_SIZE || size > (1u << 20)) { CloseHandle(f); return NULL; }
    char *buf = (char *)calloc(size + 1, 1);
    if (buf && !ReadFile(f, buf, size, &got, NULL)) { free(buf); buf = NULL; }
    CloseHandle(f);
    return buf;
}

/* The built game is current when game\build.json names this kit's version. */
static BOOL build_is_current(void) {
    wchar_t exe[MAX_PATH], stamp[MAX_PATH], ver[MAX_PATH];
    join(exe, g_game, L"nds_runner.exe");
    join(stamp, g_game, L"build.json");
    join(ver, g_kit, L"port\\VERSION");
    if (!file_exists(exe)) return FALSE;
    char *s = read_small(stamp), *v = read_small(ver);
    BOOL ok = FALSE;
    if (s && v) {
        char *end = v + strlen(v);
        while (end > v && (end[-1] == '\n' || end[-1] == '\r' || end[-1] == ' ')) *--end = 0;
        char needle[128];
        snprintf(needle, sizeof needle, "\"port_version\": \"%s\"", v);
        ok = strstr(s, needle) != NULL;
    }
    free(s); free(v);
    return ok;
}

static BOOL pick_rom(wchar_t *out) {
    OPENFILENAMEW ofn;
    ZeroMemory(&ofn, sizeof ofn);
    out[0] = 0;
    ofn.lStructSize = sizeof ofn;
    ofn.lpstrFilter = L"Nintendo DS ROM (*.nds)\0*.nds\0All files\0*.*\0";
    ofn.lpstrFile = out;
    ofn.nMaxFile = MAX_PATH;
    ofn.lpstrTitle = L"Select Super Xros Wars Red (Japan, TLTJ). A text patch of this ROM is OK.";
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_HIDEREADONLY;
    return GetOpenFileNameW(&ofn);
}

static void set_font(HWND w) { SendMessageW(w, WM_SETFONT, (WPARAM)g_font, TRUE); }

static void update_time(void) {
    DWORD s = (GetTickCount() - g_started) / 1000;
    wchar_t t[64];
    swprintf(t, 64, L"Elapsed %u:%02u", s / 60, s % 60);
    SetWindowTextW(g_time, t);
}

static void handle_line(char *line) {
    wchar_t wide[1024];
    if (strncmp(line, "@progress ", 10) == 0) {
        int done = 0, total = 1, off = 0;
        if (sscanf(line + 10, "%d %d %n", &done, &total, &off) >= 2 && total > 0) {
            SendMessageW(g_bar, PBM_SETRANGE32, 0, total * 100);
            SendMessageW(g_bar, PBM_SETPOS, done * 100, 0);
            MultiByteToWideChar(CP_UTF8, 0, line + 10 + off, -1, wide, 1024);
            SetWindowTextW(g_status, wide);
        }
    } else if (strncmp(line, "@error ", 7) == 0) {
        MultiByteToWideChar(CP_UTF8, 0, line + 7, -1, g_error, 1024);
    }
}

static DWORD WINAPI reader(LPVOID unused) {
    (void)unused;
    char buf[4096], line[4096];
    size_t used = 0;
    DWORD got;
    while (ReadFile(g_pipe, buf, sizeof buf, &got, NULL) && got) {
        for (DWORD i = 0; i < got; i++) {
            char c = buf[i];
            if (c == '\n' || used == sizeof line - 1) {
                line[used] = 0;
                if (used && line[used - 1] == '\r') line[used - 1] = 0;
                PostMessageW(g_wnd, WM_BUILD_LINE, 0, (LPARAM)_strdup(line));
                used = 0;
            } else {
                line[used++] = c;
            }
        }
    }
    WaitForSingleObject(g_proc, INFINITE);
    GetExitCodeProcess(g_proc, &g_exit_code);
    PostMessageW(g_wnd, WM_BUILD_DONE, 0, 0);
    return 0;
}

static LRESULT CALLBACK wndproc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
    case WM_BUILD_LINE:
        handle_line((char *)lp);
        free((void *)lp);
        return 0;
    case WM_BUILD_DONE:
        KillTimer(w, ID_TIMER);
        DestroyWindow(w);
        return 0;
    case WM_TIMER:
        update_time();
        return 0;
    case WM_COMMAND:
        if (LOWORD(wp) != IDC_CANCEL) break;
        /* fall through */
    case WM_CLOSE:
        if (MessageBoxW(w, L"Stop building? You can start again later.", APP_TITLE,
                        MB_YESNO | MB_ICONQUESTION) == IDYES) {
            g_cancelled = TRUE;
            TerminateJobObject(g_job, 1); /* python, cmake, ninja and clang */
        }
        return 0;
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(w, m, wp, lp);
}

/* Runs a kit\port\tools script with a progress window. Returns TRUE on success. */
static BOOL run_tool(HINSTANCE inst, const wchar_t *tool, const wchar_t *args, const wchar_t *title,
                     const wchar_t *intro_text, const wchar_t *log_path) {
    wchar_t python[MAX_PATH], script[MAX_PATH], cmd[8 * MAX_PATH + 512];
    join(python, g_kit, L"python\\python.exe");
    swprintf(script, MAX_PATH, L"%ls\\port\\tools\\%ls", g_kit, tool);
    g_cancelled = FALSE;
    g_exit_code = 1;
    g_error[0] = 0;
    if (!file_exists(python) || !file_exists(script)) {
        error_box(L"The kit folder is incomplete. Unzip the whole download again "
                  L"(keep the kit folder next to this program).");
        return FALSE;
    }
    swprintf(cmd, sizeof cmd / sizeof cmd[0], L"\"%ls\" -I -X utf8 \"%ls\" %ls --progress",
             python, script, args);

    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE rd, wr;
    if (!CreatePipe(&rd, &wr, &sa, 0)) return FALSE;
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOW si;
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = wr;
    si.hStdError = wr;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    PROCESS_INFORMATION pi;
    g_job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION lim;
    ZeroMemory(&lim, sizeof lim);
    lim.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(g_job, JobObjectExtendedLimitInformation, &lim, sizeof lim);
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED,
                        NULL, g_base, &si, &pi)) {
        CloseHandle(rd); CloseHandle(wr);
        error_box(L"Could not start the bundled Python.");
        return FALSE;
    }
    AssignProcessToJobObject(g_job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    CloseHandle(wr);
    g_proc = pi.hProcess;
    g_pipe = rd;

    WNDCLASSW wc;
    ZeroMemory(&wc, sizeof wc);
    wc.lpfnWndProc = wndproc;
    wc.hInstance = inst;
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    wc.lpszClassName = L"SxwLauncher";
    wc.hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1));
    static BOOL registered = FALSE;
    if (!registered) registered = RegisterClassW(&wc) != 0;
    UINT dpi = GetDpiForSystem();
#define S(v) MulDiv((v), dpi, 96)
    RECT r = {0, 0, S(480), S(170)};
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    AdjustWindowRect(&r, style, FALSE);
    g_wnd = CreateWindowW(wc.lpszClassName, title, style,
                          CW_USEDEFAULT, CW_USEDEFAULT, r.right - r.left, r.bottom - r.top,
                          NULL, NULL, inst, NULL);
    NONCLIENTMETRICSW ncm;
    ncm.cbSize = sizeof ncm;
    SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, sizeof ncm, &ncm, 0);
    g_font = CreateFontIndirectW(&ncm.lfMessageFont);
    HWND intro = CreateWindowW(L"STATIC",
        intro_text,
        WS_CHILD | WS_VISIBLE, S(16), S(14), S(448), S(20), g_wnd, NULL, inst, NULL);
    g_status = CreateWindowW(L"STATIC", L"Starting...", WS_CHILD | WS_VISIBLE,
                             S(16), S(46), S(448), S(20), g_wnd, (HMENU)IDC_STATUS, inst, NULL);
    g_bar = CreateWindowW(PROGRESS_CLASSW, NULL, WS_CHILD | WS_VISIBLE | PBS_SMOOTH,
                          S(16), S(74), S(448), S(22), g_wnd, (HMENU)IDC_BAR, inst, NULL);
    g_time = CreateWindowW(L"STATIC", L"Elapsed 0:00", WS_CHILD | WS_VISIBLE,
                           S(16), S(124), S(200), S(20), g_wnd, (HMENU)IDC_TIME, inst, NULL);
    HWND cancel = CreateWindowW(L"BUTTON", L"Cancel", WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                S(374), S(118), S(90), S(28), g_wnd, (HMENU)IDC_CANCEL, inst, NULL);
#undef S
    set_font(intro); set_font(g_status); set_font(g_time); set_font(cancel);
    ShowWindow(g_wnd, SW_SHOW);
    g_started = GetTickCount();
    SetTimer(g_wnd, ID_TIMER, 1000, NULL);
    CloseHandle(CreateThread(NULL, 0, reader, NULL, 0, NULL));

    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    g_wnd = NULL;
    CloseHandle(g_pipe);
    CloseHandle(g_proc);
    CloseHandle(g_job);
    if (g_cancelled) return FALSE;
    if (g_exit_code != 0) {
        wchar_t text[2048];
        swprintf(text, 2048, L"The build did not finish.\n\n%ls\n\nDetails: %ls",
                 g_error[0] ? g_error : L"(no message)", log_path);
        error_box(text);
        return FALSE;
    }
    return TRUE;
}

static BOOL run_build(HINSTANCE inst) {
    wchar_t args[4 * MAX_PATH + 64], log[MAX_PATH];
    swprintf(args, sizeof args / sizeof args[0], L"--kit \"%ls\" --rom \"%ls\" --out \"%ls\"",
             g_kit, g_rom, g_game);
    join(log, g_game, L"build.log");
    BOOL ok = run_tool(inst, L"build_game.py", args, APP_TITLE L" - first start",
                       L"Building the game from your ROM. This happens once and takes a few minutes.",
                       log);
    if (!ok && wcsstr(g_error, L"not supported")) DeleteFileW(g_rom);
    return ok;
}

/* Builds android\DigimonSuperXrosWarsRecomp.apk for the player's own phone. */
static int build_apk(HINSTANCE inst) {
    wchar_t tools[MAX_PATH], outdir[MAX_PATH], sdk_marker[MAX_PATH], log[MAX_PATH], apk[MAX_PATH];
    join(tools, g_base, L"android-tools");
    join(outdir, g_base, L"android");
    join(sdk_marker, tools, L"sdk\\ndk");
    join(log, outdir, L"android-build.log");
    join(apk, outdir, L"DigimonSuperXrosWarsRecomp.apk");
    BOOL first = GetFileAttributesW(sdk_marker) == INVALID_FILE_ATTRIBUTES;
    const wchar_t *question = first
        ? L"Build an Android APK of the game for your own phone.\n\n"
          L"The first time, this downloads Java, Gradle and the Android SDK/NDK from their official "
          L"sources (about 3 GB, kept in android-tools\\) and takes 10-20 minutes. Later builds are "
          L"much faster.\n\n"
          L"By choosing Yes you accept the Android SDK License Agreement:\n"
          L"https://developer.android.com/studio/terms\n\n"
          L"The APK contains the game. Install it only on your own device and never share it.\n\n"
          L"Continue?"
        : L"Build (or rebuild) the Android APK for your own phone?\n\n"
          L"The APK contains the game. Install it only on your own device and never share it.";
    if (MessageBoxW(NULL, question, APP_TITLE, MB_YESNO | MB_ICONQUESTION) != IDYES) return 0;
    CreateDirectoryW(outdir, NULL);
    wchar_t args[6 * MAX_PATH + 128];
    swprintf(args, sizeof args / sizeof args[0],
             L"--kit \"%ls\" --game \"%ls\" --out \"%ls\" --tools \"%ls\" --accept-android-licenses",
             g_kit, g_game, outdir, tools);
    if (!run_tool(inst, L"build_android.py", args, APP_TITLE L" - Android APK",
                  L"Building the Android app. The first time includes a large download.", log))
        return 1;
    wchar_t text[1024];
    swprintf(text, 1024,
             L"The APK is ready:\n%ls\n\n"
             L"1. Copy it to your phone and install it (allow installing from this source).\n"
             L"2. Copy your ROM to the phone too; the app asks for it on first start.\n\n"
             L"Android 9 or newer, 64-bit ARM. Experimental: please report problems.", apk);
    MessageBoxW(NULL, text, APP_TITLE, MB_OK | MB_ICONINFORMATION);
    wchar_t sel[MAX_PATH + 16];
    swprintf(sel, MAX_PATH + 16, L"/select,\"%ls\"", apk);
    ShellExecuteW(NULL, L"open", L"explorer.exe", sel, NULL, SW_SHOWNORMAL);
    return 0;
}

static int launch_game(int argc, wchar_t **argv, int first_extra) {
    wchar_t exe[MAX_PATH], bios[MAX_PATH], cfg[MAX_PATH], sav[MAX_PATH], logp[MAX_PATH];
    join(exe, g_game, L"nds_runner.exe");
    join(bios, g_game, L"bios");
    join(cfg, g_game, L"game.toml");
    join(sav, g_save, L"SXW.sav");
    join(logp, g_game, L"runner.log");
    CreateDirectoryW(g_save, NULL);
    CreateDirectoryW(bios, NULL);
    size_t cap = 8 * MAX_PATH + 512;
    for (int i = first_extra; i < argc; i++) cap += wcslen(argv[i]) + 3;
    wchar_t *cmd = (wchar_t *)calloc(cap, sizeof(wchar_t));
    swprintf(cmd, cap,
             L"\"%ls\" \"%ls\" --interactive --freebios --rom \"%ls\" --generated-firmware "
             L"--boot direct --rtc-host --config \"%ls\" --save-path \"%ls\"",
             exe, bios, g_rom, cfg, sav);
    for (int i = first_extra; i < argc; i++) {
        wcscat(cmd, L" \"");
        wcscat(cmd, argv[i]);
        wcscat(cmd, L"\"");
    }
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE log = CreateFileW(logp, GENERIC_WRITE, FILE_SHARE_READ, &sa, CREATE_ALWAYS, 0, NULL);
    STARTUPINFOW si;
    ZeroMemory(&si, sizeof si);
    si.cb = sizeof si;
    if (log != INVALID_HANDLE_VALUE) {
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdOutput = log;
        si.hStdError = log;
        si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    }
    PROCESS_INFORMATION pi;
    BOOL ok = CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, g_game, &si, &pi);
    free(cmd);
    if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
    if (!ok) {
        error_box(L"Could not start game\\nds_runner.exe.");
        return 1;
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    if (code != 0) {
        wchar_t text[1024];
        swprintf(text, 1024, L"The game exited with an error (code %lu).\n\nLog: %ls",
                 (unsigned long)code, logp);
        error_box(text);
    }
    return (int)code;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmdline, int show) {
    (void)prev; (void)cmdline; (void)show;
    /* DPI awareness comes from launcher.manifest. */
    INITCOMMONCONTROLSEX icc = {sizeof icc, ICC_PROGRESS_CLASS | ICC_STANDARD_CLASSES};
    InitCommonControlsEx(&icc);

    GetModuleFileNameW(NULL, g_base, MAX_PATH);
    wchar_t *slash = wcsrchr(g_base, L'\\');
    if (slash) *slash = 0;
    join(g_kit, g_base, L"kit");
    join(g_game, g_base, L"game");
    join(g_save, g_base, L"save");
    wchar_t romdir[MAX_PATH];
    join(romdir, g_base, L"rom");
    join(g_rom, romdir, L"SXW.nds");

    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    int next = 1;
    BOOL rebuild = FALSE, android = FALSE;
    wchar_t chosen[MAX_PATH] = L"";
    for (; next < argc; next++) {
        if (wcscmp(argv[next], L"--rebuild") == 0) rebuild = TRUE;
        else if (wcscmp(argv[next], L"--android") == 0) android = TRUE;
        else break;
    }
    if (next < argc) {
        size_t n = wcslen(argv[next]);
        if (n > 4 && _wcsicmp(argv[next] + n - 4, L".nds") == 0) wcsncpy(chosen, argv[next++], MAX_PATH - 1);
    }

    /* A test write tells us early if the folder is read-only (e.g. Program Files). */
    wchar_t probe[MAX_PATH];
    join(probe, g_base, L".write-test");
    HANDLE t = CreateFileW(probe, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_FLAG_DELETE_ON_CLOSE, NULL);
    if (t == INVALID_HANDLE_VALUE) {
        error_box(L"This folder is not writable. Move the whole folder somewhere you own "
                  L"(for example Documents or a games folder), not Program Files.");
        return 1;
    }
    CloseHandle(t);

    if (chosen[0] || !file_exists(g_rom)) {
        if (!chosen[0]) {
            MessageBoxW(NULL,
                L"Welcome! This port needs your own copy of\n\n"
                L"    Digimon Story: Super Xros Wars Red (Japan)\n\n"
                L"as a .nds ROM file. A translation patch of that ROM is OK when it "
                L"changes text and graphics only. The file is checked, then the game is "
                L"built from it once. Nothing is downloaded and the ROM never leaves this folder.",
                APP_TITLE, MB_OK | MB_ICONINFORMATION);
            if (!pick_rom(chosen)) return 0;
        }
        CreateDirectoryW(romdir, NULL);
        if (_wcsicmp(chosen, g_rom) != 0 && !CopyFileW(chosen, g_rom, FALSE)) {
            error_box(L"Could not copy the ROM into the rom folder.");
            return 1;
        }
        rebuild = TRUE;
    }
    if (rebuild || !build_is_current()) {
        if (!run_build(inst)) return 1;
    }
    if (android) return build_apk(inst);
    return launch_game(argc, argv, next);
}
