local common = require "common"
local ports = "0-1"
local duration = common.getenv_number("DURATION_MS", 10000)

common.configure(ports)
pktgen.start(ports)
pktgen.delay(duration)
pktgen.stop(ports)
pktgen.delay(250)
common.emit(ports, "dual-port")
pktgen.quit()
