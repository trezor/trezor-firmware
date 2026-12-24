# Origin: XKCP, Keccak-p[1600] for ARMv7-M

`KeccakP-1600-armv7m-24rounds.s` is a subset of
`lib/low/KeccakP-1600/ARM/KeccakP-1600-inplace-32bi-armv7m-le-gcc.s` of the
[eXtended Keccak Code Package](https://github.com/XKCP/XKCP) at commit
`79847d2922fff4470ca640dfa9de4fd9ea8be43a`, by Ronny Van Keer for the Keccak
team, released to the public domain (CC0 1.0, see the file's header).

Kept unchanged: lines 1-477 (the header, the bit-interleaving and round
macros, the state and stack offsets) and lines 1114-1175
(`KeccakP1600_Permute_24rounds`, the round constants and
`KeccakP1600_Permute`). Left out: the byte interface (`Initialize`,
`AddByte(s)`, `OverwriteBytes`, `ExtractBytes`, ...), `Permute_Nrounds` and
`Permute_12rounds`, which the signer does not call. The state is in the
32-bit bit-interleaved layout: `slh_keccak_xkcp.c` converts the signer's 25
lanes to it and back around each permutation (SLH_KECCAK_XKCP=1).
