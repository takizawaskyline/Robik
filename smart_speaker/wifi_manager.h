#pragma once

namespace WifiManager {
void begin();
void loop();       // следит за связью и переподключается
bool connected();
}
