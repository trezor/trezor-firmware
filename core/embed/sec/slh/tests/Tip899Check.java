// TRON TIP-899 vectors (tip899_vectors.py) against TRON's own implementation:
// BouncyCastle's SLH-DSA as java-tron's SLHDSA.java calls it (PR 7150):
// keygen from the 48-byte seed through FixedSecureRandom, deterministic
// signing with a bare private key (opt_rand = PK.seed), pure FIPS 205 with
// an empty context, and verification. CI only (the runner's Java and the
// BouncyCastle jar java-tron pins, checked by SHA-256):
//
//   java -cp bcprov-jdk18on-1.86.jar Tip899Check.java tip899_vectors.txt
//
// Each input line: seed, message (may be empty), private key, public key,
// signature, in hex, separated by single spaces. Prints a Markdown table
// and exits 1 on any difference.

import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.List;
import org.bouncycastle.crypto.AsymmetricCipherKeyPair;
import org.bouncycastle.crypto.generators.SLHDSAKeyPairGenerator;
import org.bouncycastle.crypto.params.SLHDSAKeyGenerationParameters;
import org.bouncycastle.crypto.params.SLHDSAParameters;
import org.bouncycastle.crypto.params.SLHDSAPrivateKeyParameters;
import org.bouncycastle.crypto.params.SLHDSAPublicKeyParameters;
import org.bouncycastle.crypto.prng.FixedSecureRandom;
import org.bouncycastle.crypto.signers.SLHDSASigner;
import org.bouncycastle.util.encoders.Hex;

public class Tip899Check {
  public static void main(String[] args) throws Exception {
    List<String> lines = Files.readAllLines(Paths.get(args[0]));
    int failed = 0;
    System.out.println("| vector | private key | public key | signature | verifies |");
    System.out.println("|---|---|---|---|---|");
    int i = 0;
    for (String line : lines) {
      if (line.isEmpty()) {
        continue;
      }
      String[] f = line.split(" ", -1);
      byte[] seed = Hex.decode(f[0]);
      byte[] msg = Hex.decode(f[1]);
      byte[] sk = Hex.decode(f[2]);
      byte[] pk = Hex.decode(f[3]);
      byte[] sig = Hex.decode(f[4]);

      SLHDSAKeyPairGenerator gen = new SLHDSAKeyPairGenerator();
      gen.init(
          new SLHDSAKeyGenerationParameters(
              new FixedSecureRandom(seed), SLHDSAParameters.sha2_128s));
      AsymmetricCipherKeyPair kp = gen.generateKeyPair();
      byte[] bcSk = ((SLHDSAPrivateKeyParameters) kp.getPrivate()).getEncoded();
      byte[] bcPk = ((SLHDSAPublicKeyParameters) kp.getPublic()).getEncoded();

      // Signing as java-tron does: from the 64-byte private key of the
      // vector (TRON's format), a bare key: deterministic.
      SLHDSASigner signer = new SLHDSASigner();
      signer.init(true, new SLHDSAPrivateKeyParameters(SLHDSAParameters.sha2_128s, sk));
      byte[] bcSig = signer.generateSignature(msg);

      SLHDSASigner verifier = new SLHDSASigner();
      verifier.init(false, new SLHDSAPublicKeyParameters(SLHDSAParameters.sha2_128s, pk));
      boolean verifies = verifier.verifySignature(msg, sig);

      boolean skOk = Arrays.equals(bcSk, sk);
      boolean pkOk = Arrays.equals(bcPk, pk);
      boolean sigOk = Arrays.equals(bcSig, sig);
      if (!(skOk && pkOk && sigOk && verifies)) {
        failed++;
      }
      System.out.printf(
          "| %d | %s | %s | %s | %s |%n",
          ++i, mark(skOk), mark(pkOk), mark(sigOk), verifies ? "yes" : "**NO**");
    }
    System.out.println();
    System.out.println(
        failed == 0
            ? "BouncyCastle (java-tron's implementation) gives the same keys and signatures."
            : "**" + failed + " vector(s) differ from BouncyCastle.**");
    System.exit(failed == 0 ? 0 : 1);
  }

  private static String mark(boolean ok) {
    return ok ? "same" : "**DIFFERS**";
  }
}
