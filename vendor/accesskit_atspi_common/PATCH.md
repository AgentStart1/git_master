# AccessKit AT-SPI disabled state

Source files and the normalized manifest come from the published
[accesskit_atspi_common 0.19.1](https://crates.io/crates/accesskit_atspi_common/0.19.1)
crate at c88605b96d04431f9c3c792464a0f2f253480e94. The crate SHA-256 is
`023da0e5097f46df7092d5280b02efb9bbf8d93298daeced42652463e357d636`.
The original MIT and Apache licenses are included.

The only production change is the state mapping in `src/node.rs` from
[AccessKit #788](https://github.com/AccessKit/accesskit/commit/6ee0558b6315b3ef1594db24ce45a030ecac7cb5).
Without it a disabled button still reports Enabled and Sensitive on AT-SPI.
GPUI 0.3 uses accesskit_unix 0.22, which requires the 0.19 adapter series.
Remove the Cargo patch and this directory when the compatible released adapter
includes that change. Verify empty workspace and missing daily log on Linux.

The regression in `src/simplified.rs` checks the translated state of the same button before and after disabling it. Run with `cargo test --manifest-path vendor/accesskit_atspi_common/Cargo.toml --features simplified-api --target-dir target`.
