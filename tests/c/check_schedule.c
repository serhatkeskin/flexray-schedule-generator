/* Independent consistency check of a generated schedule header, written in C so the
 * tables are compiled and read back the way an embedded stack would see them.
 * Build: cc -std=c99 -Wall -Wextra -Wpedantic -Werror -I<dir> -include <header> check_schedule.c
 */
#include <stdio.h>
#include <stdlib.h>

static int is_power_of_two(unsigned value)
{
    return value != 0u && (value & (value - 1u)) == 0u;
}

static unsigned smaller(unsigned a, unsigned b)
{
    return a < b ? a : b;
}

int main(void)
{
    unsigned errors = 0u;
    size_t i;
    size_t j;

    for (i = 0u; i < FRSCHED_STATIC_COUNT; ++i) {
        const frsched_triggering_t *t = &frsched_static[i];
        if (t->slot_id < 1u || t->slot_id > FRSCHED_G_NUMBER_OF_STATIC_SLOTS) {
            printf("static entry %zu: slot %u outside the static segment\n", i, t->slot_id);
            ++errors;
        }
        if (!is_power_of_two(t->cycle_repetition) || t->cycle_repetition > FRSCHED_CYCLE_COUNT ||
            t->base_cycle >= t->cycle_repetition) {
            printf("static entry %zu: invalid cycle filter %u/%u\n", i, t->base_cycle,
                   t->cycle_repetition);
            ++errors;
        }
        if (t->payload_bytes > 2u * FRSCHED_G_PAYLOAD_LENGTH_STATIC_WORDS) {
            printf("static entry %zu: %u bytes exceed the static payload\n", i, t->payload_bytes);
            ++errors;
        }
        for (j = i + 1u; j < FRSCHED_STATIC_COUNT; ++j) {
            const frsched_triggering_t *u = &frsched_static[j];
            unsigned period = smaller(t->cycle_repetition, u->cycle_repetition);
            if (t->slot_id == u->slot_id && (t->channels & u->channels) != 0u &&
                t->base_cycle % period == u->base_cycle % period) {
                printf("slot %u: entries %zu and %zu share a cycle\n", t->slot_id, i, j);
                ++errors;
            }
        }
    }
#ifdef FRSCHED_DYNAMIC_COUNT
    for (i = 0u; i < FRSCHED_DYNAMIC_COUNT; ++i) {
        const frsched_triggering_t *t = &frsched_dynamic[i];
        if (t->slot_id <= FRSCHED_G_NUMBER_OF_STATIC_SLOTS || t->slot_id > 2047u) {
            printf("dynamic entry %zu: frame ID %u not in the dynamic range\n", i, t->slot_id);
            ++errors;
        }
        if (i > 0u && t->slot_id <= frsched_dynamic[i - 1u].slot_id) {
            printf("dynamic entry %zu: frame IDs not strictly increasing\n", i);
            ++errors;
        }
    }
#endif
    printf("%u static entries checked, %u errors\n", (unsigned)FRSCHED_STATIC_COUNT, errors);
    return errors == 0u ? EXIT_SUCCESS : EXIT_FAILURE;
}
