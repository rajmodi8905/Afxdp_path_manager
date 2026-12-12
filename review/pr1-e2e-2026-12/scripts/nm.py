def node_memory(node):
    text = open(f'/sys/devices/system/node/node{node}/meminfo').read()
    free = int(re.search(r'MemFree:\s+(\d+)', text).group(1)) // 1024
    order9 = [int(x) for x in re.search(rf'Node {node}, zone\s+Normal\s+([\d ]+)',
                                         open('/proc/buddyinfo').read()).group(1).split()][9:]
    return {'free_mb': free, 'free_2m_blocks': sum(count << (order - 9) for order, count in enumerate(order9, 9))}



