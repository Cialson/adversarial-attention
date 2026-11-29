void decrypt(unsigned char *buf, size_t n, const unsigned char *key, size_t klen) {
    for (size_t i = 0; i < n; i++) {
        buf[i] ^= key[i % klen];
        buf[i] = (buf[i] << 3) | (buf[i] >> 5);
    }
}
