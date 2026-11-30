"""Test the compiled r8s profile selection and thermal ceiling decisions."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


source = Path('drivers/gpu/arm/exynos/frontend/gpex_clock.c').read_text()


def function(signature):
    start = source.index(signature + '\n{')
    return source[start:source.index('\n}', start) + 2]


header = '''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>

#define IS_ENABLED(n) 1
#define READ_ONCE(x) (x)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define GPU_LOG(...) ((void)0)
enum { TMU_LOCK, R8S_PROFILE_LOCK, NUMBER_LOCK };
struct level { unsigned int clock, voltage; };
static struct {
    int gpu_max_clock, gpu_min_clock, gpu_max_clock_limit, r8s_default_max_clock;
    int max_lock, min_lock, cur_clock, table_size;
    int user_max_lock[NUMBER_LOCK];
    struct level *table;
} clk_info;
static bool thermal = true, dvfs = true;
static bool gpex_thermal_is_enabled(void) { return thermal; }
static bool gpex_dvfs_get_status(void) { return dvfs; }
static bool gpex_pm_get_power_status(void) { return true; }
'''

cases = '''
int main(void)
{
    struct level levels[] = {
        {897000, 760000}, {832000, 730000}, {800000, 712500}, {156000, 600000}
    };

    clk_info.table = levels;
    clk_info.table_size = sizeof(levels) / sizeof(levels[0]);
    clk_info.gpu_min_clock = 156000;
    clk_info.gpu_max_clock = 800000;
    clk_info.gpu_max_clock_limit = 800000;
    r8s_prepare_gpu_profiles();
    assert(!clk_info.r8s_default_max_clock);

    levels[1].voltage = 0;
    clk_info.gpu_max_clock_limit = 897000;
    r8s_prepare_gpu_profiles();
    assert(!clk_info.r8s_default_max_clock);
    levels[1].voltage = 730000;
    levels[0].voltage = 0;
    r8s_prepare_gpu_profiles();
    assert(clk_info.gpu_max_clock == 832000 && clk_info.gpu_max_clock_limit == 832000);
    assert(clk_info.user_max_lock[R8S_PROFILE_LOCK] == 800000);

    levels[0].voltage = 760000;
    clk_info.gpu_max_clock = 800000;
    clk_info.gpu_max_clock_limit = 897000;
    r8s_prepare_gpu_profiles();
    assert(clk_info.gpu_max_clock == 897000 && clk_info.max_lock == 800000);
    assert(gpu_check_target_clock(897000) == 800000);

    clk_info.user_max_lock[R8S_PROFILE_LOCK] = 897000;
    clk_info.max_lock = 897000;
    assert(gpu_check_target_clock(897000) == 897000);
    assert(gpu_check_target_clock(920000) < 0);
    clk_info.max_lock = 156000;
    assert(gpu_check_target_clock(897000) == 156000);
    dvfs = false;
    assert(gpu_check_target_clock(897000) == 156000);
    clk_info.max_lock = 897000;
    thermal = false;
    assert(gpu_check_target_clock(897000) == 800000);
    dvfs = true;
    assert(gpu_check_target_clock(897000) == 800000);
    puts("PASS: r8s GPU firmware limits, ASV entries, default cap and thermal precedence");
}
'''

with TemporaryDirectory(prefix='r8s-gpu-profile-') as directory:
    test = Path(directory) / 'profile.c'
    binary = Path(directory) / 'profile'
    test.write_text('\n'.join([
        header, function('int gpex_clock_get_table_idx(int clock)'),
        function('static void r8s_prepare_gpu_profiles(void)'),
        function('static int gpu_check_target_clock(int clock)'), cases,
    ]))
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-sign-compare',
                    '-fsanitize=undefined', str(test), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
