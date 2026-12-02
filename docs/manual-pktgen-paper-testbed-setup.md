# Installation and setup for Pktgen testing on amma

Complete these steps in order. No manager launch or traffic generation is required.

## 1. Install the required packages

Review the proposed package changes first:

```bash
sudo apt-get update
sudo apt-get -s install --no-upgrade liblua5.3-dev lua5.3 numactl
```

Proceed only if the plan does not replace the NVIDIA/Mellanox driver stack, change the kernel, or remove unrelated packages:

```bash
sudo apt-get install --no-upgrade liblua5.3-dev lua5.3 numactl
```

Verify the installation:

```bash
pkg-config --modversion lua5.3
numactl --hardware
```

Do not run a distribution upgrade, install another DPDK version, or replace the NIC drivers as part of this setup.

## 2. Prepare the dedicated network links

Use these two direct cable connections with suitable 100 GbE cables/transceivers:

- `enp193s0f0np0` ↔ `enp129s0f0np0`.
- `enp193s0f1np1` ↔ `enp129s0f1np1`.

Keep SSH/default-route networking on a different interface. Check before changing any benchmark port:

```bash
ip -4 route show default
ip -6 route show default
ip -br address
```

If any of the four ports carries management traffic, stop and have the administrator separate it first.

Set the dedicated ports to MTU 1500 and bring them up:

```bash
sudo ip link set dev enp129s0f0np0 mtu 1500 up
sudo ip link set dev enp129s0f1np1 mtu 1500 up
sudo ip link set dev enp193s0f0np0 mtu 1500 up
sudo ip link set dev enp193s0f1np1 mtu 1500 up
```

Verify all four links show `Speed: 100000Mb/s` and `Link detected: yes`:

```bash
for iface in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
    sudo ethtool "$iface"
    sudo ethtool --show-fec "$iface"
done
```

Resolve any speed/FEC mismatch before proceeding.

Have the administrator configure these dedicated ports without DHCP, global IP addresses, or bridge/bond membership. Prevent automatic network-management policies from changing their configuration, without disabling management networking or NetworkManager globally. The temporary KNI interface `amma_kni0` must also be exempt from automatic link-down policies.

Do not bind these ports to `vfio-pci`, `igb_uio`, or `uio_pci_generic`.

## 3. Configure privileged execution

Arrange approved privileged access for networking, memory locking, performance counters, mounts, and kernel-module operations. Temporary sudo authentication alone is insufficient for unattended operation; use the site's approved privilege mechanism.

Check memory-locking and performance-counter access:

```bash
sudo sh -c 'ulimit -l unlimited; ulimit -l'
sudo perf stat -a -C 24 \
    -e cycles,instructions,cache-references,cache-misses,context-switches,cpu-migrations,task-clock \
    -- sleep 1
```

The memory-lock limit should be `unlimited`. Resolve permission errors or unsupported counters before proceeding.

Do not store sudo passwords, add unrestricted `NOPASSWD: ALL`, or weaken security sysctls unnecessarily.

## 4. Configure KNI module signing, only if required

Check signature-enforcement policy:

```bash
sudo mokutil --sb-state
sed -n '1p' /proc/sys/kernel/modules_disabled
```

Kernel-module loading must be allowed. If Secure Boot or another policy enforces module signatures, arrange an administrator-approved signing key trusted by the running kernel. If enforcement is disabled and site policy allows custom modules, skip the key-enrollment steps.

Prefer a site-managed signing key. If a new key is required, create it in a protected directory:

```bash
sudo install -d -m 0700 /etc/amma-bench/module-signing
sudo openssl req -new -x509 -newkey rsa:2048 -nodes -days 3650 \
    -subj '/CN=amma benchmark module signing/' \
    -keyout /etc/amma-bench/module-signing/MOK.priv \
    -outform DER -out /etc/amma-bench/module-signing/MOK.der
sudo chmod 0600 /etc/amma-bench/module-signing/MOK.priv
sudo mokutil --import /etc/amma-bench/module-signing/MOK.der
```

Do not overwrite an existing key. Complete MOK enrollment at the machine's console during a planned reboot, then verify:

```bash
sudo mokutil --test-key /etc/amma-bench/module-signing/MOK.der
```

Provision an approved privileged module-signing procedure using the kernel's `scripts/sign-file`. Keep the private key root-readable only; do not place it or the enrollment password in the repository or chat. Do not disable Secure Boot merely to avoid signing.

## 5. Reserve the machine

- Reserve amma exclusively for the testing window.
- Stop unrelated workloads through their normal owner/service procedures.
- Keep console/BMC access available.
- Arrange a maintenance window without automatic reboots.
- Ensure the repository account can write build/results directories and has sufficient disk space: initially budget 20 GiB for builds and 50 GiB for results.
