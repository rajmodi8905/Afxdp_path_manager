package.path = package.path .. ";?.lua;app/?.lua;test/?.lua;bench/generator/pktgen/?.lua;"
require "Pktgen"

local M = {}

function M.getenv_number(name, default)
    local value = os.getenv(name)
    if value == nil or value == "" then return default end
    local number = tonumber(value)
    assert(number ~= nil, name .. " must be numeric")
    return number
end

function M.configure(ports)
    local size = M.getenv_number("FRAME_SIZE", 64)
    local rate = M.getenv_number("RATE_PERCENT", 10)
    pktgen.screen("off")
    pktgen.clear("all")
    pktgen.set(ports, "count", 0)
    pktgen.set(ports, "rate", rate)
    pktgen.set(ports, "size", size)
    pktgen.set(ports, "burst", 64)
    pktgen.set(ports, "sport", 49152)
    pktgen.set(ports, "dport", 48879)
    pktgen.set_proto(ports, "udp")
end

function M.emit(ports, label)
    local stats = pktgen.portStats(ports, "port")
    for port = 0, 31 do
        local entry = stats[port]
        if entry ~= nil then
            print(string.format(
                'GENERATOR_JSON {"generator":"dpdk-pktgen","profile":"%s","port":%d,"ipackets":%d,"opackets":%d,"ibytes":%d,"obytes":%d,"ierrors":%d,"oerrors":%d,"rx_nombuf":%d,"imissed":%d}',
                label, port, entry.ipackets, entry.opackets, entry.ibytes,
                entry.obytes, entry.ierrors, entry.oerrors,
                entry.rx_nombuf, entry.imissed))
        end
    end
end

return M
