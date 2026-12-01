"""Exercise the r8s Sweep table and thermal clamp before compiling the Image."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


GPU = Path('drivers/gpu/arm/exynos')


def function(path, signature):
    code = Path(path).read_text()
    start = code.index(signature + '\n{')
    return code[start:code.index('\n}', start) + 2]


header = '''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>

#define IS_ENABLED(option) 1
#define CONFIG_MODEL_R8S 1
#define ARRAY_SIZE(values) (sizeof(values) / sizeof((values)[0]))
#define GPU_LOG(...) ((void)0)
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, new_value) ((value) = (new_value))
#define pr_warn_ratelimited(...) ((void)0)
#define pr_warn_once(...) ((void)0)

typedef uint32_t u32;
struct dvfs_rate_volt { unsigned long rate; unsigned int volt; };
struct level { unsigned int clock; };
static struct level clocks[] = {{832000}, {800000}, {702000}, {156000}};
static struct level qos[] = {{832000}, {800000}};
static struct level *clock_table = clocks, *clqos_table = qos;
static struct {
    struct { int row; } gpu_dvfs_table_size, gpu_cl_pmqos_table_size;
    unsigned int g3d_cmu_cal_id;
    int gpu_max_clock;
} dt_info = {{4}, {2}, 10, 800000};
static struct { int max_lock, min_lock, cur_clock; } clk_info;
static bool sweep_gpu_timeout;
static unsigned int cal_max = 897000, cal_volt = 737500, cal_levels = 4;
static bool dvfs = true, tmu = true;
static bool gpex_dvfs_get_status(void) { return dvfs; }
static bool gpex_thermal_is_enabled(void) { return tmu; }
static bool gpex_pm_get_power_status(void) { return true; }
static unsigned int cal_dfs_get_max_freq(unsigned int id)
{
    assert(id == dt_info.g3d_cmu_cal_id);
    return cal_max;
}
static unsigned int cal_dfs_get_lv_num(unsigned int id)
{
    assert(id == dt_info.g3d_cmu_cal_id);
    return cal_levels;
}
static int cal_dfs_get_rate_asv_table(unsigned int id, struct dvfs_rate_volt *rates)
{
    assert(id == dt_info.g3d_cmu_cal_id);
    rates[0] = (struct dvfs_rate_volt){cal_max, cal_volt};
    return cal_levels;
}
static int gpex_clock_get_table_idx(int clock)
{
    for (unsigned int i = 0; i < ARRAY_SIZE(clocks); i++)
        if (clocks[i].clock == (unsigned int)clock)
            return i;
    return -1;
}
'''

cases = '''
int main(void)
{
    verify_pll_switch();
    cal_max = 832000;
    r8s_sweep_gpu_table();
    assert(dt_info.gpu_max_clock == 800000 && clocks[0].clock == 832000);
    cal_max = 897000;
    cal_levels = 49;
    r8s_sweep_gpu_table();
    assert(dt_info.gpu_max_clock == 800000 && clocks[0].clock == 832000);
    cal_levels = 4;
    cal_volt = 0;
    r8s_sweep_gpu_table();
    assert(dt_info.gpu_max_clock == 800000 && clocks[0].clock == 832000);
    cal_volt = 737500;
    r8s_sweep_gpu_table();
    assert(dt_info.gpu_max_clock == 1196000 && clocks[0].clock == 1196000);
    assert(qos[0].clock == 1196000 && clocks[1].clock == 800000);
    assert(gpu_check_target_clock(1196000) == 1196000);
    clk_info.min_lock = 1196000;
    clk_info.max_lock = 702000;
    assert(gpu_check_target_clock(1196000) == 702000);
    dvfs = false;
    assert(gpu_check_target_clock(1196000) == 702000);
    clk_info.max_lock = 0;
    tmu = false;
    assert(gpu_check_target_clock(1196000) == 800000);
    assert(gpu_check_target_clock(897000) == -EINVAL);
    assert(r8s_pms_khz((514U << 16) | (4U << 8)) == 3341000U);
    assert(r8s_pms_khz((184U << 16) | (4U << 8)) == 1196000U);
    assert(r8s_pms_khz(0) == 0);
    verify_gpu_timeout();
    puts("PASS: r8s Sweep defaults, TMU priority, PLL switch and timeout recovery");
}
'''

mmu_fixture = '''
typedef uint64_t ktime_t;
struct kbase_device { int unused; };
#define MMU_AS_REG(as_nr, reg) (as_nr)
#define AS_STATUS_AS_ACTIVE 1
#define R8S_MMU_READY_TIMEOUT_US 10000
#define dev_err_ratelimited(...) ((void)0)
static ktime_t now;
static unsigned int active_reads, reads;
static void cpu_relax(void) {}
static ktime_t ktime_get(void) { return now; }
static ktime_t ktime_add_us(ktime_t start, uint64_t us) { return start + us; }
static bool ktime_before(ktime_t start, ktime_t end) { return start < end; }
static u32 kbase_reg_read(struct kbase_device *kbdev, unsigned int as_nr)
{
    (void)kbdev;
    assert(as_nr == 2);
    now += 1000;
    return reads++ < active_reads;
}
static int clock_requests;
static int gpex_clock_set(int target)
{
    clock_requests++;
    clk_info.cur_clock = gpu_check_target_clock(target);
    return 0;
}
'''

mmu_cases = '''
static void verify_gpu_timeout(void)
{
    struct kbase_device kbdev = {0};

    tmu = true;
    dvfs = true;
    clk_info.max_lock = 0;
    clk_info.cur_clock = 800000;
    active_reads = 1000;
    assert(wait_ready(&kbdev, 2) == -ETIMEDOUT);
    assert(reads == 10 && !sweep_gpu_timeout);
    gpex_clock_restore_safe_rate();
    assert(clock_requests == 0);

    reads = 0;
    clk_info.cur_clock = 1196000;
    active_reads = 2;
    assert(!wait_ready(&kbdev, 2) && reads == 3);
    assert(!sweep_gpu_timeout && gpu_check_target_clock(1196000) == 1196000);

    active_reads = 1000;
    assert(wait_ready(&kbdev, 2) == -ETIMEDOUT);
    assert(sweep_gpu_timeout && gpu_check_target_clock(1196000) == 800000);
    clk_info.max_lock = 702000;
    gpex_clock_restore_safe_rate();
    gpex_clock_restore_safe_rate();
    assert(clock_requests == 1 && clk_info.cur_clock == 702000);
    clk_info.max_lock = 0;
    assert(gpu_check_target_clock(1196000) == 800000);
}
'''

pll_fixture = '''
enum { PLL_G3D, MUX_CLKCMU_G3D_SWITCH_USER, MUX_CLK_G3D_BUSD,
       CLK_BLK_G3D_UID_GPU_IPCLKPORT_CLK };
struct cmucal_pll_table { unsigned long rate; unsigned short pdiv, mdiv, sdiv; };
static struct cmucal_pll_table hardware = {897000000, 13, 897, 1};
static bool pll_write_fails, mux_readback_fails;
static int mux, writes;

#define min(a, b) ((a) < (b) ? (a) : (b))

static unsigned long ra_recalc_rate(unsigned int id)
{
    if (id == MUX_CLKCMU_G3D_SWITCH_USER) return 400000000;
    if (id == CLK_BLK_G3D_UID_GPU_IPCLKPORT_CLK && mux) return 400000000;
    return hardware.rate;
}
static int ra_set_value(unsigned int id, unsigned int value)
{
    assert(id == MUX_CLK_G3D_BUSD);
    mux = value;
    return 0;
}
static unsigned long ra_get_value(unsigned int id)
{
    assert(id == MUX_CLK_G3D_BUSD);
    return mux_readback_fails ? 0 : mux;
}
static int ra_set_integer_pll(unsigned int id, struct cmucal_pll_table *config)
{
    assert(id == PLL_G3D && mux == 1);
    writes++;
    if (pll_write_fails && config->rate == 1196000000) return -EIO;
    hardware = *config;
    return 0;
}
'''

pll_cases = '''
static void verify_pll_switch(void)
{
    struct cmucal_pll_table native = hardware;
    struct cmucal_pll_table sweep = {1196000000, 4, 184, 0};

    pll_write_fails = true;
    assert(r8s_sweep_g3d_switch_pll(&sweep, &native) == -EIO);
    assert(writes == 2 && !mux && hardware.rate == native.rate);
    assert(hardware.pdiv == native.pdiv && hardware.mdiv == native.mdiv);
    pll_write_fails = false;
    mux_readback_fails = true;
    assert(r8s_sweep_g3d_switch_pll(&sweep, &native) == -EIO && writes == 2);
    mux_readback_fails = false;
    assert(!r8s_sweep_g3d_switch_pll(&sweep, &native));
    assert(hardware.rate == sweep.rate && !mux);
    assert(!r8s_sweep_g3d_switch_pll(&native, &native));
    assert(hardware.rate == native.rate && !mux);
    assert(hardware.pdiv == native.pdiv && hardware.mdiv == native.mdiv);
}
'''

with TemporaryDirectory(prefix='r8s-sweep-') as directory:
    test = Path(directory) / 'sweep.c'
    binary = Path(directory) / 'sweep'
    test.write_text('\n'.join([
        Path('include/soc/samsung/exynos9830-r8s-sweep.h').read_text(), header,
        function(GPU / 'backend/gpexbe_devicetree.c', 'static void r8s_sweep_gpu_table(void)'),
        function(GPU / 'frontend/gpex_clock.c', 'int gpex_clock_get_max_lock(void)'),
        function(GPU / 'frontend/gpex_clock.c', 'static int gpu_check_target_clock(int clock)'),
        mmu_fixture,
        function(GPU / 'frontend/gpex_clock.c', 'void gpex_clock_note_gpu_timeout(void)'),
        function(GPU / 'frontend/gpex_clock.c', 'void gpex_clock_restore_safe_rate(void)'),
        function('drivers/gpu/arm/bv_r38p1/mmu/mali_kbase_mmu_hw_direct.c',
                 'static int wait_ready(struct kbase_device *kbdev,\n\t\tunsigned int as_nr)'),
        mmu_cases,
        function('drivers/soc/samsung/cal-if/fvmap.c', 'static unsigned long r8s_pms_khz(u32 pms)'),
        pll_fixture,
        function('drivers/soc/samsung/cal-if/cal-if.c',
                 'static int r8s_sweep_g3d_write_pll(struct cmucal_pll_table *pll)'),
        function('drivers/soc/samsung/cal-if/cal-if.c',
                 'static int r8s_sweep_g3d_switch_pll(struct cmucal_pll_table *target,\n'
                 '\t\t\t\t   struct cmucal_pll_table *fallback)'),
        pll_cases,
        cases,
    ]))
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=undefined', str(test), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
