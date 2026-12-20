/* Hosted-test translation unit for the Gate D interpreter resolver helpers.
 *
 * This file includes the exact shipped source. Every helper it can reach is a
 * pure parse, path or byte comparison. The production PIE, the hosted NDK
 * source compile and every device run compile load_observer.c directly and
 * never define GATE_D_LOAD_OBSERVER_TEST_SEAM, so no shipped object gains a
 * test entry point. The seam forwards to the same map parser, canonical path
 * matcher, bounded name lookup and duplicate guard used by the resolver. */
#define GATE_D_LOAD_OBSERVER_TEST_SEAM 1
#include "load_observer.c"
