local common = require "common"
local ports = os.getenv("PKTGEN_PORTS") or "0"
local duration = common.getenv_number("DURATION_MS", 10000)

common.configure(ports)
pktgen.latency(ports, "enable")
pktgen.start(ports)
pktgen.delay(duration)
pktgen.stop(ports)
pktgen.delay(250)
common.emit(ports, "latency")
local latency = pktgen.pktStats(ports)
for port = 0, 31 do
    local entry = latency[port]
    if entry ~= nil then
        print(string.format(
            'LATENCY_JSON {"generator":"dpdk-pktgen","port":%d,"avg_latency_us":%d,"min_avg_latency_us":%d,"max_avg_latency_us":%d,"jitter_pct":%d}',
            port, entry.avg_latency or 0, entry.min_avg_latency or 0,
            entry.max_avg_latency or 0, entry.jitter_count or 0))
    end
end
pktgen.quit()
