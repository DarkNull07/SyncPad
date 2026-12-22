/*
 * syncpad_input.dll - capture layer for SyncPad Link (laptop to laptop).
 *
 * One dedicated TIME_CRITICAL thread owns:
 *   - WH_MOUSE_LL / WH_KEYBOARD_LL hooks (block local input while captured,
 *     detect screen edges and hotkeys),
 *   - Raw Input (RIDEV_INPUTSINK) for unaccelerated mouse deltas and
 *     high-resolution wheel / hwheel,
 *   - ClipCursor 1x1 while captured (reasserted on WM_DISPLAYCHANGE and
 *     every 250 ms),
 *   - the panic chord (hold Ctrl+Alt+Esc), the heartbeat watchdog and
 *     WTS session-lock auto-release. All of these release capture inside
 *     the DLL, without waiting for Python.
 * Events go into a single-producer / single-consumer lock-free ring that
 * si_poll() drains.
 *
 * Build: native/syncpad_input/build.bat (MSVC x64).
 */
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0601
#include <windows.h>
#include <wtsapi32.h>
#include <string.h>

#define SI_EXPORT __declspec(dllexport)
#define SI_VERSION 0x00010200 /* 1.2.0 */

/* ---- public types (mirrored in host/syncpad/linkinput.py) ---- */
typedef struct {
    int dwell_ms;     /* edge dwell before EDGE fires (0 = immediate) */
    int watchdog_ms;  /* release if no heartbeat for this long (0 = 500) */
    int panic_ms;     /* Ctrl+Alt+Esc hold time (0 = 600) */
    int toggle_vk;    /* toggle hotkey VK (0 = none, default VK_SCROLL) */
    int flags;        /* bit0: enable Ctrl+Alt+Left/Right cycle hotkeys */
} si_config;

typedef struct {
    int id;
    int side;   /* 0 left, 1 right, 2 top, 3 bottom */
    int coord;  /* x for left/right, y for top/bottom (virtual-desktop px) */
    int start;  /* segment start along the edge (inclusive) */
    int end;    /* segment end along the edge (inclusive) */
} si_edge;

typedef struct {
    int kind;
    int a, b, c;
    unsigned int time; /* GetTickCount */
} si_event;

enum {
    SI_MOVE = 1,     /* a=dx (1/256 px), b=dy (1/256 px) */
    SI_WHEEL = 2,    /* a=vertical, b=horizontal; WHEEL_DELTA(120)*8 per notch */
    SI_KEY = 3,      /* a=scancode | 0x100 (E0) | 0x200 (E1), b=down, c=vk */
    SI_BTN = 4,      /* a=button 0 left,1 right,2 middle,3 x1,4 x2; b=down */
    SI_EDGE = 5,     /* a=edge id, b=pos along segment 0..65536 */
    SI_HOTKEY = 6,   /* a=action: 1 toggle, 2 previous, 3 next */
    SI_PANIC = 7,
    SI_RELEASED = 8, /* a=reason */
    SI_LOCK = 9
};

enum { R_API = 1, R_PANIC = 2, R_WATCHDOG = 3, R_LOCK = 4, R_STOP = 5 };

/* ---- ring buffer (SPSC: producer = hook thread, consumer = si_poll) ---- */
#define RING 8192
static si_event g_ring[RING];
static volatile LONG g_head; /* written by producer */
static volatile LONG g_tail; /* written by consumer */
static volatile LONG g_dropped;
static HANDLE g_evt;

static void push(int kind, int a, int b, int c) {
    LONG h = g_head, t = g_tail;
    if (((h + 1) & (RING - 1)) == t) { InterlockedIncrement(&g_dropped); return; }
    si_event *e = &g_ring[h];
    e->kind = kind; e->a = a; e->b = b; e->c = c; e->time = GetTickCount();
    MemoryBarrier();
    g_head = (h + 1) & (RING - 1);
    SetEvent(g_evt);
}

/* ---- state ---- */
#define WM_SI_CAPTURE (WM_APP + 1)
#define WM_SI_QUIT (WM_APP + 2)
#define TIMER_ID 1
#define MAX_EDGES 32
#define CAP_ALL 1
#define CAP_KEYS 2

static HMODULE g_mod;
static HANDLE g_thread;
static DWORD g_tid;
static HWND g_hwnd;
static HHOOK g_mh, g_kh;
static HANDLE g_ready;
static volatile LONG g_running;
static volatile LONG g_captured;    /* 0 off, CAP_ALL mouse and keyboard, CAP_KEYS keyboard only */
static volatile LONG g_last_hb;
static POINT g_clip_pt;
static si_config g_cfg;
static CRITICAL_SECTION g_edge_cs;
static si_edge g_edges[MAX_EDGES];
static int g_nedges;
static int g_edge_cur = -1;    /* index of edge being touched */
static DWORD g_edge_since;
static int g_edge_fired;
static int g_edge_pos;
static unsigned char g_remote[512]; /* key pressed while captured */
static unsigned char g_btn_remote[5];
static int g_ctrl, g_alt, g_esc;    /* physical modifier state for panic */
static DWORD g_panic_since;
static int g_panic_done;            /* reported once per hold */
static int g_edge_hold;             /* just came back: leave the edge before crossing again */
static int g_abs_have; static LONG g_abs_x, g_abs_y; /* absolute devices */

static int key_index(const KBDLLHOOKSTRUCT *k) {
    int sc = (int)(k->scanCode & 0xFF);
    if (k->flags & LLKHF_EXTENDED) sc |= 0x100;
    if (k->vkCode == VK_PAUSE) sc = 0x1FE; /* E1 1D 45: private table slot */
    return sc & 0x1FF;
}

static void apply_clip(void) {
    if (g_captured != CAP_ALL) return;
    RECT r = { g_clip_pt.x, g_clip_pt.y, g_clip_pt.x + 1, g_clip_pt.y + 1 };
    ClipCursor(&r);
}

static void release(int reason) {
    LONG was = InterlockedExchange(&g_captured, 0);
    if (was) {
        if (was == CAP_ALL) ClipCursor(NULL);
        g_edge_hold = 1;
        push(SI_RELEASED, reason, 0, 0);
    }
    g_panic_since = 0;
}

static void do_capture(int on, int x, int y) {
    if (on) {
        /* bit 2 (a hotkey still held down) stays, or its autorepeat would fire again */
        for (int i = 0; i < (int)sizeof g_remote; i++) g_remote[i] &= 2;
        memset(g_btn_remote, 0, sizeof g_btn_remote);
        if (on == CAP_KEYS) {               /* a viewing window has the mouse itself */
            g_edge_cur = -1;
            InterlockedExchange(&g_last_hb, (LONG)GetTickCount());
            if (InterlockedExchange(&g_captured, CAP_KEYS) == CAP_ALL) ClipCursor(NULL);
            return;
        }
        g_clip_pt.x = x; g_clip_pt.y = y;
        g_abs_have = 0;
        g_edge_cur = -1;
        InterlockedExchange(&g_last_hb, (LONG)GetTickCount());
        SetCursorPos(x, y);
        InterlockedExchange(&g_captured, CAP_ALL);
        apply_clip();
    } else {
        release(R_API);
    }
}

/* ---- edges ---- */
static void edge_check(POINT pt) {
    int hit = -1, pos = 0;
    EnterCriticalSection(&g_edge_cs);
    for (int i = 0; i < g_nedges; i++) {
        const si_edge *e = &g_edges[i];
        int along, touch;
        switch (e->side) {
        case 0: touch = pt.x <= e->coord; along = pt.y; break;
        case 1: touch = pt.x >= e->coord; along = pt.y; break;
        case 2: touch = pt.y <= e->coord; along = pt.x; break;
        default: touch = pt.y >= e->coord; along = pt.x; break;
        }
        if (touch && along >= e->start && along <= e->end) {
            int len = e->end - e->start;
            hit = i;
            pos = len > 0 ? (int)(((long long)(along - e->start) << 16) / len) : 0;
            break;
        }
    }
    LeaveCriticalSection(&g_edge_cs);
    if (g_edge_hold) {
        if (hit >= 0) hit = -1; else g_edge_hold = 0;
    }
    if (hit != g_edge_cur) {
        g_edge_cur = hit; g_edge_since = GetTickCount(); g_edge_fired = 0;
    }
    g_edge_pos = pos;
}

static void edge_tick(void) {
    if (g_edge_cur < 0 || g_edge_fired || g_captured) return;
    if ((int)(GetTickCount() - g_edge_since) >= g_cfg.dwell_ms) {
        int id;
        EnterCriticalSection(&g_edge_cs);
        id = g_edge_cur < g_nedges ? g_edges[g_edge_cur].id : -1;
        LeaveCriticalSection(&g_edge_cs);
        g_edge_fired = 1;
        if (id >= 0) push(SI_EDGE, id, g_edge_pos, 0);
    }
}

/* ---- hooks ---- */
static LRESULT CALLBACK mouse_proc(int code, WPARAM wp, LPARAM lp) {
    if (code != HC_ACTION) return CallNextHookEx(NULL, code, wp, lp);
    MSLLHOOKSTRUCT *m = (MSLLHOOKSTRUCT *)lp;
    if (m->flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED))
        return CallNextHookEx(NULL, code, wp, lp);
    int btn = -1, down = 0;
    switch (wp) {
    case WM_LBUTTONDOWN: btn = 0; down = 1; break;
    case WM_LBUTTONUP: btn = 0; break;
    case WM_RBUTTONDOWN: btn = 1; down = 1; break;
    case WM_RBUTTONUP: btn = 1; break;
    case WM_MBUTTONDOWN: btn = 2; down = 1; break;
    case WM_MBUTTONUP: btn = 2; break;
    case WM_XBUTTONDOWN: btn = HIWORD(m->mouseData) == XBUTTON2 ? 4 : 3; down = 1; break;
    case WM_XBUTTONUP: btn = HIWORD(m->mouseData) == XBUTTON2 ? 4 : 3; break;
    }
    if (g_captured == CAP_ALL) {
        if (btn >= 0) {
            if (down) g_btn_remote[btn] = 1;
            if (down || g_btn_remote[btn]) {
                g_btn_remote[btn] = (unsigned char)down;
                push(SI_BTN, btn, down, 0);
                return 1;
            }
            /* button-up for a press that started locally: let it through */
            return CallNextHookEx(NULL, code, wp, lp);
        }
        /* The wheel comes from here: precision touchpads scroll through the hook but not Raw Input. */
        if (wp == WM_MOUSEWHEEL) push(SI_WHEEL, (short)HIWORD(m->mouseData) * 8, 0, 0);
        else if (wp == WM_MOUSEHWHEEL) push(SI_WHEEL, 0, (short)HIWORD(m->mouseData) * 8, 0);
        return 1; /* moves come from Raw Input */
    }
    if (btn >= 0 && !down && g_btn_remote[btn]) {
        g_btn_remote[btn] = 0;
        push(SI_BTN, btn, 0, 0);
        return 1;
    }
    if (wp == WM_MOUSEMOVE && !g_captured) { edge_check(m->pt); edge_tick(); }
    return CallNextHookEx(NULL, code, wp, lp);
}

static LRESULT CALLBACK key_proc(int code, WPARAM wp, LPARAM lp) {
    if (code != HC_ACTION) return CallNextHookEx(NULL, code, wp, lp);
    KBDLLHOOKSTRUCT *k = (KBDLLHOOKSTRUCT *)lp;
    if (k->flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED))
        return CallNextHookEx(NULL, code, wp, lp);
    int down = !(k->flags & LLKHF_UP);
    DWORD vk = k->vkCode;

    /* physical modifier tracking for the panic chord and hotkeys */
    if (vk == VK_LCONTROL || vk == VK_RCONTROL || vk == VK_CONTROL) g_ctrl = down;
    else if (vk == VK_LMENU || vk == VK_RMENU || vk == VK_MENU) g_alt = down;
    else if (vk == VK_ESCAPE) g_esc = down;
    if (g_ctrl && g_alt && g_esc) { if (!g_panic_since) g_panic_since = GetTickCount() | 1; }
    else { g_panic_since = 0; g_panic_done = 0; }

    int idx = key_index(k);
    int sc = idx;
    if (vk == VK_PAUSE) sc = 0x200 | 0x45;

    /* hotkeys (swallowed; key-up of a swallowed hotkey is swallowed too) */
    if (g_cfg.toggle_vk && vk == (DWORD)g_cfg.toggle_vk) {
        if (down && !(g_remote[idx] & 2)) push(SI_HOTKEY, 1, 0, 0);
        g_remote[idx] = down ? (g_remote[idx] | 2) : (g_remote[idx] & ~2);
        return 1;
    }
    if (vk == VK_LEFT || vk == VK_RIGHT) {
        if (g_remote[idx] & 2) {                /* held since the hotkey: once per press */
            if (!down) g_remote[idx] &= ~2;
            return 1;
        }
        if ((g_cfg.flags & 1) && g_ctrl && g_alt && down) {
            g_remote[idx] |= 2;
            push(SI_HOTKEY, vk == VK_LEFT ? 2 : 3, 0, 0);
            return 1;
        }
    }

    if (g_captured) {
        if (down) {
            g_remote[idx] |= 1;
            push(SI_KEY, sc, 1, (int)vk);
            return 1;
        }
        if (g_remote[idx] & 1) {
            g_remote[idx] &= ~1;
            push(SI_KEY, sc, 0, (int)vk);
            return 1;
        }
        /* key pressed before capture: deliver its key-up locally */
        return CallNextHookEx(NULL, code, wp, lp);
    }
    if (!down && (g_remote[idx] & 1)) {
        /* pressed while captured, released after: finish it remotely */
        g_remote[idx] &= ~1;
        push(SI_KEY, sc, 0, (int)vk);
        return 1;
    }
    return CallNextHookEx(NULL, code, wp, lp);
}

/* ---- raw input ---- */
static void on_raw(HRAWINPUT h) {
    RAWINPUT ri;
    UINT sz = sizeof ri;
    if (GetRawInputData(h, RID_INPUT, &ri, &sz, sizeof(RAWINPUTHEADER)) == (UINT)-1) return;
    if (ri.header.dwType != RIM_TYPEMOUSE || g_captured != CAP_ALL) return;
    RAWMOUSE *m = &ri.data.mouse;
    LONG dx = 0, dy = 0;
    if (m->usFlags & MOUSE_MOVE_ABSOLUTE) {
        int vd = (m->usFlags & MOUSE_VIRTUAL_DESKTOP) != 0;
        int w = GetSystemMetrics(vd ? SM_CXVIRTUALSCREEN : SM_CXSCREEN);
        int hgt = GetSystemMetrics(vd ? SM_CYVIRTUALSCREEN : SM_CYSCREEN);
        LONG ax = (LONG)((long long)m->lLastX * w * 256 / 65535);
        LONG ay = (LONG)((long long)m->lLastY * hgt * 256 / 65535);
        if (g_abs_have) { dx = ax - g_abs_x; dy = ay - g_abs_y; }
        g_abs_x = ax; g_abs_y = ay; g_abs_have = 1;
    } else {
        dx = m->lLastX * 256; dy = m->lLastY * 256;
    }
    if (dx || dy) push(SI_MOVE, dx, dy, 0);
}

/* ---- window / thread ---- */
static void tick(void) {
    DWORD now = GetTickCount();
    /* Also without capture: on the laptop being controlled the chord throws the other one out. */
    if (g_panic_since && !g_panic_done && (int)(now - g_panic_since) >= g_cfg.panic_ms) {
        g_panic_done = 1;
        release(R_PANIC);
        push(SI_PANIC, 0, 0, 0);
        return;
    }
    if (g_captured) {
        if ((int)(now - (DWORD)g_last_hb) >= g_cfg.watchdog_ms) { release(R_WATCHDOG); return; }
        apply_clip();
    }
    edge_tick();
}

/* Ctrl+Alt+Del, a UAC prompt or the lock screen: the hooks see no key-ups there, so forget what is held. */
static void CALLBACK on_desktop(HWINEVENTHOOK h, DWORD ev, HWND w, LONG o, LONG c, DWORD t, DWORD ms) {
    (void)h; (void)ev; (void)w; (void)o; (void)c; (void)t; (void)ms;
    int was = g_captured;
    g_ctrl = g_alt = g_esc = 0;
    g_panic_done = 0;
    release(R_LOCK);
    memset(g_remote, 0, sizeof g_remote);
    memset(g_btn_remote, 0, sizeof g_btn_remote);
    if (was) push(SI_LOCK, 0, 0, 0);
}

static LRESULT CALLBACK wnd_proc(HWND h, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_INPUT: on_raw((HRAWINPUT)lp); break; /* fall to DefWindowProc for cleanup */
    case WM_TIMER: tick(); return 0;
    case WM_DISPLAYCHANGE: apply_clip(); break;
    case WM_WTSSESSION_CHANGE:
        if (wp == WTS_SESSION_LOCK || wp == WTS_CONSOLE_DISCONNECT || wp == WTS_REMOTE_DISCONNECT) {
            release(R_LOCK);
            push(SI_LOCK, (int)wp, 0, 0);
        }
        return 0;
    case WM_SI_CAPTURE:
        do_capture((int)wp, (int)(short)LOWORD(lp), (int)(short)HIWORD(lp));
        return 0;
    }
    return DefWindowProcW(h, msg, wp, lp);
}

static DWORD WINAPI thread_main(LPVOID arg) {
    (void)arg;
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
    WNDCLASSW wc = {0};
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = g_mod;
    wc.lpszClassName = L"SyncPadInputSink";
    RegisterClassW(&wc);
    /* hidden top-level window: receives WM_DISPLAYCHANGE and WTS messages */
    g_hwnd = CreateWindowExW(WS_EX_TOOLWINDOW, wc.lpszClassName, L"", WS_POPUP,
                             0, 0, 0, 0, NULL, NULL, g_mod, NULL);
    RAWINPUTDEVICE rid = { 0x01, 0x02, RIDEV_INPUTSINK, g_hwnd };
    RegisterRawInputDevices(&rid, 1, sizeof rid);
    WTSRegisterSessionNotification(g_hwnd, NOTIFY_FOR_THIS_SESSION);
    g_mh = SetWindowsHookExW(WH_MOUSE_LL, mouse_proc, g_mod, 0);
    g_kh = SetWindowsHookExW(WH_KEYBOARD_LL, key_proc, g_mod, 0);
    HWINEVENTHOOK dh = SetWinEventHook(EVENT_SYSTEM_DESKTOPSWITCH, EVENT_SYSTEM_DESKTOPSWITCH, NULL,
                                       on_desktop, 0, 0, WINEVENT_OUTOFCONTEXT);
    SetTimer(g_hwnd, TIMER_ID, 50, NULL);
    InterlockedExchange(&g_running, (g_hwnd && g_mh && g_kh) ? 1 : -1);
    SetEvent(g_ready);

    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        if (msg.message == WM_SI_QUIT) break;
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    release(R_STOP);
    KillTimer(g_hwnd, TIMER_ID);
    if (dh) UnhookWinEvent(dh);
    if (g_mh) UnhookWindowsHookEx(g_mh);
    if (g_kh) UnhookWindowsHookEx(g_kh);
    g_mh = g_kh = NULL;
    rid.dwFlags = RIDEV_REMOVE; rid.hwndTarget = NULL;
    RegisterRawInputDevices(&rid, 1, sizeof rid);
    WTSUnRegisterSessionNotification(g_hwnd);
    DestroyWindow(g_hwnd);
    g_hwnd = NULL;
    UnregisterClassW(L"SyncPadInputSink", g_mod);
    return 0;
}

/* ---- exports ---- */
SI_EXPORT int si_version(void) { return SI_VERSION; }

SI_EXPORT int si_start(const si_config *cfg) {
    if (g_thread) return 1;
    memset(&g_cfg, 0, sizeof g_cfg);
    if (cfg) g_cfg = *cfg; else { g_cfg.toggle_vk = VK_SCROLL; g_cfg.flags = 1; }
    if (g_cfg.watchdog_ms <= 0) g_cfg.watchdog_ms = 500;
    if (g_cfg.panic_ms <= 0) g_cfg.panic_ms = 600;
    if (g_cfg.dwell_ms < 0) g_cfg.dwell_ms = 0;
    g_head = g_tail = 0; g_dropped = 0;
    memset(g_remote, 0, sizeof g_remote);
    memset(g_btn_remote, 0, sizeof g_btn_remote);
    g_ctrl = g_alt = g_esc = 0; g_panic_since = 0; g_panic_done = 0; g_edge_hold = 0;
    g_ready = CreateEventW(NULL, TRUE, FALSE, NULL);
    g_running = 0;
    g_thread = CreateThread(NULL, 0, thread_main, NULL, 0, &g_tid);
    if (!g_thread) return 0;
    WaitForSingleObject(g_ready, 5000);
    CloseHandle(g_ready); g_ready = NULL;
    if (g_running != 1) { /* hooks failed */
        PostThreadMessageW(g_tid, WM_SI_QUIT, 0, 0);
        WaitForSingleObject(g_thread, 2000);
        CloseHandle(g_thread); g_thread = NULL;
        return 0;
    }
    return 1;
}

SI_EXPORT void si_stop(void) {
    if (!g_thread) return;
    PostThreadMessageW(g_tid, WM_SI_QUIT, 0, 0);
    WaitForSingleObject(g_thread, 3000);
    CloseHandle(g_thread);
    g_thread = NULL; g_running = 0;
    ClipCursor(NULL); /* belt and braces */
    g_captured = 0;
    SetEvent(g_evt);
}

/* on: 0 off, 1 mouse and keyboard, 2 keyboard only (x, y unused). Returns the same numbers. */
SI_EXPORT int si_capture(int on, int x, int y) {
    if (!g_thread || !g_hwnd) return 0;
    SendMessageW(g_hwnd, WM_SI_CAPTURE, (WPARAM)(on == CAP_KEYS ? CAP_KEYS : on ? CAP_ALL : 0),
                 MAKELPARAM((WORD)(short)x, (WORD)(short)y));
    return g_captured;
}

SI_EXPORT int si_captured(void) { return g_captured; }

SI_EXPORT int si_set_edges(const si_edge *edges, int n) {
    if (n < 0) n = 0;
    if (n > MAX_EDGES) n = MAX_EDGES;
    EnterCriticalSection(&g_edge_cs);
    if (n && edges) memcpy(g_edges, edges, sizeof(si_edge) * n);
    g_nedges = edges ? n : 0;
    g_edge_cur = -1;
    LeaveCriticalSection(&g_edge_cs);
    return g_nedges;
}

SI_EXPORT int si_set_hotkeys(int toggle_vk, int cycle_enabled, int panic_ms) {
    g_cfg.toggle_vk = toggle_vk;
    g_cfg.flags = cycle_enabled ? (g_cfg.flags | 1) : (g_cfg.flags & ~1);
    if (panic_ms > 0) g_cfg.panic_ms = panic_ms;
    return 1;
}

SI_EXPORT void si_heartbeat(void) { InterlockedExchange(&g_last_hb, (LONG)GetTickCount()); }

SI_EXPORT int si_dropped(void) { return g_dropped; }

SI_EXPORT int si_poll(si_event *out, int max, int timeout_ms) {
    int n = 0;
    for (int pass = 0; pass < 2; pass++) {
        LONG t = g_tail;
        while (n < max && t != g_head) {
            MemoryBarrier();
            out[n++] = g_ring[t];
            t = (t + 1) & (RING - 1);
        }
        g_tail = t;
        if (n || timeout_ms <= 0 || pass) break;
        ResetEvent(g_evt);
        if (g_tail != g_head) continue;
        WaitForSingleObject(g_evt, (DWORD)timeout_ms);
    }
    return n;
}

BOOL WINAPI DllMain(HINSTANCE h, DWORD reason, LPVOID r) {
    (void)r;
    if (reason == DLL_PROCESS_ATTACH) {
        g_mod = h;
        DisableThreadLibraryCalls(h);
        InitializeCriticalSection(&g_edge_cs);
        g_evt = CreateEventW(NULL, TRUE, FALSE, NULL);
    } else if (reason == DLL_PROCESS_DETACH) {
        if (g_captured) ClipCursor(NULL);
    }
    return TRUE;
}
