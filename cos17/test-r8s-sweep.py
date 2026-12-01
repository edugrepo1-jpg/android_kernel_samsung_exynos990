"""Exercise the r8s native GPU clamp and prime PLL encoding before the build."""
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
static const int clocks[] = {800000, 702000, 572000, 156000};
static struct { int max_lock, min_lock, cur_clock; } clk_info;
static bool dvfs = true;
static bool gpex_dvfs_get_status(void) { return dvfs; }
static bool gpex_pm_get_power_status(void) { return true; }
static int gpex_clock_get_table_idx(int clock)
{
    for (unsigned int i = 0; i < ARRAY_SIZE(clocks); i++)
        if (clocks[i] == clock)
            return i;
    return -1;
}
'''

cases = '''
int main(void)
{
    assert(gpu_check_target_clock(800000) == 800000);
    clk_info.min_lock = 800000;
    clk_info.max_lock = 702000;
    assert(gpu_check_target_clock(800000) == 702000);
    assert(gpu_check_target_clock(1196000) == -EINVAL);
    assert(gpu_check_target_clock(897000) == -EINVAL);
    assert(r8s_pms_khz((514U << 16) | (4U << 8)) == 3341000U);
    assert(r8s_pms_khz(0) == 0);
    puts("PASS: r8s native GPU levels, TMU priority and prime PLL encoding");
}
'''

with TemporaryDirectory(prefix='r8s-sweep-') as directory:
    test = Path(directory) / 'sweep.c'
    binary = Path(directory) / 'sweep'
    test.write_text('\n'.join([
        Path('include/soc/samsung/exynos9830-r8s-sweep.h').read_text(), header,
        function(GPU / 'frontend/gpex_clock.c', 'static int gpu_check_target_clock(int clock)'),
        function('drivers/soc/samsung/cal-if/fvmap.c', 'static unsigned long r8s_pms_khz(u32 pms)'),
        cases,
    ]))
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=undefined', str(test), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
