FROM ubuntu:22.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -y -qq systemd systemd-sysv sudo python3 binutils iproute2 procps gcc >/dev/null \
 && useradd -m raj.modi && useradd -m other \
 && mkdir -p /home/raj.modi/Afxdp_path_manager/bench/results && touch /home/raj.modi/Afxdp_path_manager/bench/results/.paper-hardware.lock \
 && chown -R raj.modi: /home/raj.modi
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
