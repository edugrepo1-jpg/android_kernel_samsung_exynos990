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
#define ARRAY_SIZE(values) (sizeof(values) / sizeof((values)[0]))
#define GPU_LOG(...) ((void)0)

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
static unsigned int cal_max = 897000, cal_volt = 737500, cal_levels = 4;
static bool dvfs = true;
static bool gpex_dvfs_get_status(void) { return dvfs; }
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
    assert(gpu_check_target_clock(897000) == -EINVAL);
    assert(r8s_pms_khz((514U << 16) | (4U << 8)) == 3341000U);
    assert(r8s_pms_khz((184U << 16) | (4U << 8)) == 1196000U);
    assert(r8s_pms_khz(0) == 0);
    puts("PASS: r8s Sweep defaults, verified ASV input, TMU priority and PLL encodings");
}
'''

with TemporaryDirectory(prefix='r8s-sweep-') as directory:
    test = Path(directory) / 'sweep.c'
    binary = Path(directory) / 'sweep'
    test.write_text('\n'.join([
        Path('include/soc/samsung/exynos9830-r8s-sweep.h').read_text(), header,
        function(GPU / 'backend/gpexbe_devicetree.c', 'static void r8s_sweep_gpu_table(void)'),
        function(GPU / 'frontend/gpex_clock.c', 'static int gpu_check_target_clock(int clock)'),
        function('drivers/soc/samsung/cal-if/fvmap.c', 'static unsigned long r8s_pms_khz(u32 pms)'),
        cases,
    ]))
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=undefined', str(test), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
