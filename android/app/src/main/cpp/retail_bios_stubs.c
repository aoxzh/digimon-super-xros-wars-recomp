/* The Android launcher always passes --freebios. These empty dispatch tables
 * satisfy the runner's unreachable retail-BIOS branch without compiling any
 * user-dump-derived BIOS bank into the app. */
#include "runtime_arm.h"
const NdsDispatchEntry g_dispatch_arm9_bios[1] = {{0}};
const unsigned g_dispatch_arm9_bios_len = 0;
const NdsDispatchEntry g_dispatch_arm7_bios[1] = {{0}};
const unsigned g_dispatch_arm7_bios_len = 0;
