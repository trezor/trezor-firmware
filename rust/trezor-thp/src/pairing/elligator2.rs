//! Elligator 2 map to Curve25519. See also: <https://www.rfc-editor.org/info/rfc9380/>.

use crypto_bigint::{
    U256,
    ctutils::{CtEq, CtSelect},
    modular::ConstMontyForm,
};

#[allow(unreachable_pub)]
mod field {
    use crypto_bigint::{U256, const_monty_params};

    const_monty_params!(
        P25519,
        U256,
        "7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffed",
        "The prime 2^255 - 19."
    );
}

/// Element of the field GF(2^255 - 19).
type Fe = ConstMontyForm<field::P25519, { U256::LIMBS }>;

/// Decode a u-coordinate according to RFC 7748, section 5.
fn decode_coordinate(bytes: &[u8; 32]) -> Fe {
    let mut bytes = *bytes;
    bytes[31] &= 0x7f;
    Fe::new(&U256::from_le_slice(&bytes))
}

/// Encode a u-coordinate according to RFC 7748, section 5.
fn encode_coordinate(u: Fe) -> [u8; 32] {
    u.retrieve().to_le_bytes().into()
}

/// Implementation of [`CodeEntryBackend::elligator2`](super::code_entry::CodeEntryBackend::elligator2)
/// using `crypto-bigint`.
///
/// The implementation is constant-time. Follows <https://www.rfc-editor.org/rfc/rfc9380.html#ell2-opt>.
pub fn elligator2(input: &[u8; 32]) -> [u8; 32] {
    // Montgomery curve parameter A.
    const J: U256 = U256::from_u64(486662);
    // sqrt(-1)
    const C3: U256 =
        U256::from_be_hex("2b8324804fc1df0b2b4d00993dfbd7a72f431806ad2fe478c4ee1b274a0ea0b0");
    // (p - 5) / 8
    const C4: U256 =
        U256::from_be_hex("0ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffd");
    // p - 2, used for inversion
    const P_MINUS_2: U256 =
        U256::from_be_hex("7fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffeb");

    let j = Fe::new(&J);
    let c3 = Fe::new(&C3);

    let u = decode_coordinate(input);
    let tv1 = u.square();
    let tv1 = tv1 + tv1;
    let xd = tv1 + Fe::ONE;
    let x1n = -j;
    let tv2 = xd.square();
    let gxd = tv2 * xd;
    let gx1 = j * tv1;
    let gx1 = gx1 * x1n;
    let gx1 = gx1 + tv2;
    let gx1 = gx1 * x1n;
    let tv3 = gxd.square();
    let tv2 = tv3.square();
    let tv3 = tv3 * gxd;
    let tv3 = tv3 * gx1;
    let tv2 = tv2 * tv3;
    let y11 = tv2.pow(&C4);
    let y11 = y11 * tv3;
    let y12 = y11 * c3;
    let tv2 = y11.square();
    let tv2 = tv2 * gxd;
    let e1 = tv2.ct_eq(&gx1);
    let y1 = y12.ct_select(&y11, e1);
    let x2n = x1n * tv1;
    let tv2 = y1.square();
    let tv2 = tv2 * gxd;
    let e3 = tv2.ct_eq(&gx1);
    let xn = x2n.ct_select(&x1n, e3);
    let x = xn * xd.pow(&P_MINUS_2);
    encode_coordinate(x)
}

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn test_elligator2() {
        // https://elligator.org/vectors/curve25519_direct.vec
        let vectors = [
            (
                "0000000000000000000000000000000000000000000000000000000000000000",
                "0000000000000000000000000000000000000000000000000000000000000000",
            ),
            (
                "66665895c5bc6e44ba8d65fd9307092e3244bf2c18877832bd568cb3a2d38a12",
                "04d44290d13100b2c25290c9343d70c12ed4813487a07ac1176daa5925e7975e",
            ),
            (
                "673a505e107189ee54ca93310ac42e4545e9e59050aaac6f8b5f64295c8ec02f",
                "242ae39ef158ed60f20b89396d7d7eef5374aba15dc312a6aea6d1e57cacf85e",
            ),
            (
                "990b30e04e1c3620b4162b91a33429bddb9f1b70f1da6e5f76385ed3f98ab131",
                "998e98021eb4ee653effaa992f3fae4b834de777a953271baaa1fa3fef6b776e",
            ),
            (
                "341a60725b482dd0de2e25a585b208433044bc0a1ba762442df3a0e888ca063c",
                "683a71d7fca4fc6ad3d4690108be808c2e50a5af3174486741d0a83af52aeb01",
            ),
            (
                "922688fa428d42bc1fa8806998fbc5959ae801817e85a42a45e8ec25a0d7541a",
                "696f341266c64bcfa7afa834f8c34b2730be11c932e08474d1a22f26ed82410b",
            ),
            (
                "0d3b0eb88b74ed13d5f6a130e03c4ad607817057dc227152827c0506a538bb3a",
                "0b00df174d9fb0b6ee584d2cf05613130bad18875268c38b377e86dfefef177f",
            ),
            (
                "01a3ea5658f4e00622eeacf724e0bd82068992fae66ed2b04a8599be16662e35",
                "7ae4c58bc647b5646c9f5ae4c2554ccbf7c6e428e7b242a574a5a9c293c21f7e",
            ),
            (
                "1d991dff82a84afe97874c0f03a60a56616a15212fbe10d6c099aa3afcfabe35",
                "f81f235696f81df90ac2fc861ceee517bff611a394b5be5faaee45584642fb0a",
            ),
            (
                "185435d2b005a3b63f3187e64a1ef3582533e1958d30e4e4747b4d1d3376c728",
                "f938b1b320abb0635930bd5d7ced45ae97fa8b5f71cc21d87b4c60905c125d34",
            ),
        ];
        for (input, output) in vectors {
            let input: [u8; 32] = hex::decode(input).unwrap().try_into().unwrap();
            assert_eq!(hex::encode(elligator2(&input)), output);
        }
    }
}
