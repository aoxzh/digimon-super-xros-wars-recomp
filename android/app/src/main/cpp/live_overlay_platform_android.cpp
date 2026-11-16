// Dynamic live-overlay compilation is unavailable in the Android package.
// Statically generated title/promotion banks are still registered normally.
#include "live_overlay_platform.h"

const char* live_overlay_library_suffix() { return ""; }
bool live_overlay_is_final_library_path(const std::filesystem::path&) { return false; }
std::string live_overlay_bundled_tcc_command(const std::filesystem::path&) { return {}; }
