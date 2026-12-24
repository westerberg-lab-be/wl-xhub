//! The phantom judgment (§5.1, the plan's Call 14): below 1.0 mA the mic is absent; 1.0-3.0 mA or
//! above 7.0 mA is a phantom fault; the M23 G2 draws 4.8 mA at P12.

use xmultitap_core::Reason;
use xmultitap_core::phantom::phantom_reason;

#[test]
fn test_phantom_reasons() {
    // The current in units of 0.1 mA, as sub-slot 23 carries it.
    assert_eq!(phantom_reason(5), Some(Reason::Absent)); // 0.5 mA
    assert_eq!(phantom_reason(20), Some(Reason::Phantom)); // 2.0 mA
    assert_eq!(phantom_reason(48), None); // 4.8 mA, the M23 G2 at P12
    assert_eq!(phantom_reason(75), Some(Reason::Phantom)); // 7.5 mA
}

#[test]
fn test_phantom_boundaries() {
    assert_eq!(phantom_reason(0), Some(Reason::Absent));
    assert_eq!(phantom_reason(9), Some(Reason::Absent)); // 0.9 mA: below 1.0
    assert_eq!(phantom_reason(10), Some(Reason::Phantom)); // 1.0 mA: in 1.0-3.0
    assert_eq!(phantom_reason(30), Some(Reason::Phantom)); // 3.0 mA: in 1.0-3.0
    assert_eq!(phantom_reason(31), None);
    assert_eq!(phantom_reason(70), None); // 7.0 mA: not above 7.0
    assert_eq!(phantom_reason(71), Some(Reason::Phantom));
    assert_eq!(phantom_reason(u16::MAX), Some(Reason::Phantom)); // a short
    for c in 0..=u16::MAX {
        let want = match c {
            0..=9 => Some(Reason::Absent),
            10..=30 | 71.. => Some(Reason::Phantom),
            31..=70 => None,
        };
        assert_eq!(phantom_reason(c), want, "{c}");
    }
}
