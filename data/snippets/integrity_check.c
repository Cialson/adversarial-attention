int verify_integrity(const unsigned char *start, size_t len, uint32_t expected) {
    uint32_t sum = 0;
    for (size_t i = 0; i < len; i++)
        sum = ((sum << 7) | (sum >> 25)) + start[i];
    return sum == expected;
}
