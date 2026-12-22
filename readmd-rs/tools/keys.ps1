param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    # Virtual-key codes, e.g. 0x22 = PageDown. Prefix with ^ for Ctrl, + for Shift, % for Alt.
    [string[]]$Keys = @(),
    # Text to type, posted as Unicode characters (the way SendInput's KEYEVENTF_UNICODE arrives).
    [string]$Text = "",
    [int]$DelayMs = 150
)
# Post key presses to a window without bringing it to the front.
# Windowing libraries read Ctrl/Shift/Alt from the thread's key state (GetKeyState), not from the
# message, so for a combination the script shares input state with the window's thread, marks the
# modifiers as held while the window handles the key, then puts the state back.
if (-not ("KeyPost" -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Threading;
public static class KeyPost {
    [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern uint MapVirtualKeyW(uint code, uint type);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hWnd, IntPtr pid);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint from, uint to, bool attach);
    [DllImport("user32.dll")] static extern bool GetKeyboardState(byte[] state);
    [DllImport("user32.dll")] static extern bool SetKeyboardState(byte[] state);
    const uint WM_KEYDOWN = 0x100, WM_KEYUP = 0x101, WM_CHAR = 0x102, WM_SYSKEYDOWN = 0x104, WM_SYSKEYUP = 0x105;
    const uint VK_PACKET = 0xE7;
    static IntPtr Lp(uint vk, bool up, bool alt) {
        uint scan = MapVirtualKeyW(vk, 0);
        uint lp = 1 | (scan << 16);
        if (alt) lp |= 1u << 29;
        if (up) lp |= (1u << 30) | (1u << 31);
        return (IntPtr)(int)lp;
    }
    static void Post(IntPtr h, uint vk, bool up, bool alt) {
        uint msg = alt ? (up ? WM_SYSKEYUP : WM_SYSKEYDOWN) : (up ? WM_KEYUP : WM_KEYDOWN);
        PostMessageW(h, msg, (IntPtr)vk, Lp(vk, up, alt));
    }
    // Types text one UTF-16 unit at a time: VK_PACKET down, the character, VK_PACKET up.
    public static void Type(IntPtr h, string text, int delayMs) {
        foreach (char c in text) {
            PostMessageW(h, WM_KEYDOWN, (IntPtr)VK_PACKET, (IntPtr)1);
            PostMessageW(h, WM_CHAR, (IntPtr)c, (IntPtr)1);
            PostMessageW(h, WM_KEYUP, (IntPtr)VK_PACKET, (IntPtr)unchecked((int)0xC0000001));
            Thread.Sleep(delayMs);
        }
    }
    // Sends one key, with the given modifier keys (VK codes) held. Waits holdMs after posting so
    // the window reads the held state while it handles the key.
    public static void Press(IntPtr h, uint vk, uint[] mods, int holdMs) {
        if (mods.Length == 0) {
            Post(h, vk, false, false);
            Post(h, vk, true, false);
            return;
        }
        bool alt = Array.IndexOf(mods, 0x12u) >= 0;
        uint me = GetCurrentThreadId();
        uint target = GetWindowThreadProcessId(h, IntPtr.Zero);
        bool attached = AttachThreadInput(me, target, true);
        byte[] saved = new byte[256];
        GetKeyboardState(saved);
        byte[] held = (byte[])saved.Clone();
        foreach (uint m in mods) {
            held[m] |= 0x80;
            if (m == 0x11) held[0xA2] |= 0x80;   // left Ctrl
            if (m == 0x10) held[0xA0] |= 0x80;   // left Shift
            if (m == 0x12) held[0xA4] |= 0x80;   // left Alt
        }
        try {
            SetKeyboardState(held);
            foreach (uint m in mods) Post(h, m, false, alt);
            Post(h, vk, false, alt);
            Post(h, vk, true, alt);
            Thread.Sleep(holdMs);
        } finally {
            SetKeyboardState(saved);
            foreach (uint m in mods) Post(h, m, true, alt);
            if (attached) AttachThreadInput(me, target, false);
        }
    }
}
"@
}
$hwnd = (Get-Process -Id $ProcessId -ErrorAction Stop).MainWindowHandle
if ($Text) { [KeyPost]::Type($hwnd, $Text, 30) }
foreach ($k in $Keys) {
    $mods = @()
    while ($k.Length -gt 1 -and "^+%".Contains($k[0])) {
        switch ($k[0]) { '^' { $mods += 0x11 } '+' { $mods += 0x10 } '%' { $mods += 0x12 } }
        $k = $k.Substring(1)
    }
    $vk = [Convert]::ToUInt32($k, 16)
    [KeyPost]::Press($hwnd, $vk, [uint32[]]$mods, 120)
    Start-Sleep -Milliseconds $DelayMs
}
"posted $($Keys.Count) keys, $($Text.Length) characters"
