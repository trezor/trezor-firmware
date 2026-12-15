#include "slh_hw_mock.h"

mock_hash_t mock_cur;
mock_hash_t mock_saved[256];
uint32_t mock_nsaved;
uint32_t mock_hr[8];
uint32_t mock_din_writes;
uint32_t mock_blocks;
void (*mock_after_digest)(uint32_t digest[8]);
