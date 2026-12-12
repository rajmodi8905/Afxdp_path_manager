set pagination off
set $mp = *(long*)&pktmbuf_pool
printf "pool=%lx size=%u populated=%u chunks=%u header=%u elt=%u trailer=%u flags=%x\n", $mp, *(unsigned*)($mp+64), *(unsigned*)($mp+104), *(unsigned*)($mp+128), *(unsigned*)($mp+76), *(unsigned*)($mp+72), *(unsigned*)($mp+80), *(unsigned*)($mp+56)
set $h = *(long*)($mp+136)
set $i = 0
while $h != 0 && $i < 64
  printf "chunk %d addr=%lx len=%lu end=%lx\n", $i, *(long*)($h+16), *(long*)($h+32), *(long*)($h+16) + *(long*)($h+32)
  set $h = *(long*)$h
  set $i = $i + 1
end
detach
quit
