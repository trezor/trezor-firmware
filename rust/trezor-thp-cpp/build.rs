fn main() {
    cxx_build::bridge("src/lib.rs")
        .include("include")
        .std("c++17")
        .compile("trezor-thp-cpp");
    println!("cargo:rerun-if-changed=include");
}
