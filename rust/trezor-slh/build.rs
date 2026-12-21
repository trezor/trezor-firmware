//! The effective build switches, derived from the features as slh_config.h
//! derives them from its defines (src/config.rs documents the mapping).

fn main() {
    let f = |name: &str| {
        let var = format!("CARGO_FEATURE_{}", name.to_uppercase().replace('-', "_"));
        std::env::var_os(var).is_some()
    };
    let redundant = f("redundant");
    let per_step = redundant && f("redundant-per-step");
    let pass1_hash = redundant && !per_step && f("whole-pass1-hash");
    let unit_check = redundant && !per_step && !pass1_hash && f("unit-check");
    let whole = redundant && !per_step;
    let lockout = f("harden-lockout");
    let fault_store = f("fault-store");
    assert!(
        !fault_store || lockout,
        "fault-store keeps the lockout's count (harden-lockout)"
    );
    let shuffle_fors = f("shuffle-fors") && whole && !pass1_hash;
    let shuffle_any =
        shuffle_fors || f("shuffle-wots") || f("shuffle-leaves") || f("shuffle-chains");
    let infect = f("harden-infect");
    let cfgs = [
        ("slh_small", f("small")),
        ("slh_verify", f("verify")),
        ("slh_redundant", redundant),
        ("slh_require_redundant", f("require-redundant")),
        ("slh_per_step", per_step),
        ("slh_pass1_hash", pass1_hash),
        ("slh_unit_check", unit_check),
        ("slh_whole", whole),
        // The parts staged through the scratch (per step, pass-1 hash).
        ("slh_parts", per_step || pass1_hash),
        ("slh_harden_infect", infect),
        ("slh_harden_counts", f("harden-counts")),
        ("slh_harden_copy", f("harden-copy")),
        ("slh_harden_poison", f("harden-poison")),
        ("slh_harden_lockout", lockout),
        // Counting is for the lockout: without it there is nothing to count.
        ("slh_count_refusals", f("count-refusals") && lockout),
        ("slh_fault_store", fault_store),
        ("slh_shuffle_fors", shuffle_fors),
        ("slh_shuffle_wots", f("shuffle-wots")),
        ("slh_shuffle_leaves", f("shuffle-leaves")),
        ("slh_shuffle_chains", f("shuffle-chains")),
        ("slh_shuffle_any", shuffle_any),
        ("slh_random_delays", f("random-delays")),
        (
            "slh_need_rng",
            f("random-delays") || (redundant && infect) || shuffle_any,
        ),
        (
            "slh_progress_by_work",
            !f("small") && !f("progress-by-steps"),
        ),
        ("slh_test_hooks", f("test-hooks")),
    ];
    for (name, on) in cfgs {
        println!("cargo::rustc-check-cfg=cfg({name})");
        if on {
            println!("cargo::rustc-cfg={name}");
        }
    }
    println!("cargo::rerun-if-changed=build.rs");
}
