mod common;

fn main() {
    let trezors = common::find_devices();
    println!("Found {} devices: ", trezors.len());
    for t in trezors.into_iter() {
        println!("- {}", t);
        {
            let mut client =
                t.connect(&trezor_client::Config::new("trezor-client example")).unwrap();
            match client.features() {
                Ok(features) => println!("{features:?}"),
                Err(e) => println!("  {e}"),
            }
        }
    }
}
