"""Test the compiled r8s profile selection and thermal ceiling decisions."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


frontend = Path('drivers/gpu/arm/exynos/frontend')
source = (frontend / 'gpex_clock.c').read_text()
thermal_source = (frontend / 'gpex_thermal.c').read_text()


def function(signature, code=source):
    start = code.index(signature + '\n{')
    return code[start:code.index('\n}', start) + 2]


header = '''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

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

#define GPU_CLOCK_MAX_LOCK 0
#define GPU_CLOCK_MAX_UNLOCK 1
#define PAGE_SIZE 4096
#define IS_ERR(zone) ((zone) == &missing_zone)
#define PTR_ERR(zone) (-19)
#define scnprintf snprintf
#define sysfs_streq(a, b) (!strcmp(a, b))
struct thermal_zone_device { int unused; };
static struct thermal_zone_device g3d, missing_zone;
static bool zone_available = true;
static int temp_millicelsius, temp_error, max_lock_events;
static struct thermal_zone_device *thermal_zone_get_zone_by_name(const char *name)
{
    assert(!strcmp(name, "G3D"));
    return zone_available ? &g3d : &missing_zone;
}
static int thermal_zone_get_temp(struct thermal_zone_device *zone, int *temp)
{
    assert(zone == &g3d);
    *temp = temp_millicelsius;
    return temp_error;
}
static void gpex_thermal_set_status(bool enabled) { thermal = enabled; }
static int gpex_clock_lock_clock(int command, int lock_type, int rate)
{
    assert(!thermal);
    if (max_lock_events++ == 0) {
        assert(command == GPU_CLOCK_MAX_LOCK && lock_type == R8S_PROFILE_LOCK);
        assert(rate == 800000);
        clk_info.user_max_lock[lock_type] = rate;
    } else {
        assert(command == GPU_CLOCK_MAX_UNLOCK && lock_type == TMU_LOCK);
        assert(!rate && clk_info.user_max_lock[R8S_PROFILE_LOCK] == 800000);
    }
    return 0;
}
'''

cases = r'''
int main(void)
{
    char temp[PAGE_SIZE];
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
    thermal = true;
    assert(set_tmu_control("0", 1) == 1);
    assert(!thermal && max_lock_events == 2);
    assert(set_tmu_control("1", 1) == 1);
    assert(thermal && clk_info.user_max_lock[R8S_PROFILE_LOCK] == 800000);

    temp_millicelsius = 45125;
    assert(show_kernel_sysfs_gpu_temp(temp) > 0 && !strcmp(temp, "45.125\n"));
    temp_millicelsius = 0;
    assert(show_kernel_sysfs_gpu_temp(temp) > 0 && !strcmp(temp, "0.000\n"));
    temp_millicelsius = -125;
    assert(show_kernel_sysfs_gpu_temp(temp) > 0 && !strcmp(temp, "-0.125\n"));
    temp_error = -5;
    assert(show_kernel_sysfs_gpu_temp(temp) == -5);
    zone_available = false;
    assert(show_kernel_sysfs_gpu_temp(temp) == -19);
    puts("PASS: r8s GPU firmware limits, ASV entries, default cap and thermal precedence");
}
'''

with TemporaryDirectory(prefix='r8s-gpu-profile-') as directory:
    test = Path(directory) / 'profile.c'
    binary = Path(directory) / 'profile'
    test.write_text('\n'.join([
        header, function('int gpex_clock_get_table_idx(int clock)'),
        function('static void r8s_prepare_gpu_profiles(void)'),
        function('static int gpu_check_target_clock(int clock)'),
        function('void gpex_clock_r8s_reset_profile(void)'),
        function('static ssize_t set_tmu_control(const char *buf, size_t count)', thermal_source),
        function('static ssize_t show_kernel_sysfs_gpu_temp(char *buf)', thermal_source), cases,
    ]))
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror', '-Wno-sign-compare',
                    '-fsanitize=undefined', str(test), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
