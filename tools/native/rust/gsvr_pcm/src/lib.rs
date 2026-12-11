//! PCM mix of companion/unitygame.py::_pcm_from_wav: interleaved 8 / 16 bit PCM -> float32 mono (channel average + box rate reduction).
//!
//! Same arithmetic as the Python reference (_pcm_from_wav_py), step by step, so the bytes are identical:
//!   8 bit sample  = (b - 128) << 8                      16 bit = little endian i16
//!   channel mean  = int(sum / ch)      (IEEE f64 division, truncation toward zero; only whole frames)
//!   box reduction = int(sum / len)     (chunks of `step` mono samples, the last chunk may be shorter)
//!   output        = (x / 32768.0) as f32   (division by a power of two is exact in f64; one rounding to f32, same as struct.pack("<f"))
//! No fast-math, no FMA contraction (Rust never contracts float ops). C ABI for ctypes; no allocation across the boundary:
//! the caller sizes the output with gsvr_pcm_out_len and passes the buffer.

/// ABI revision of this library; the Python loader refuses a different number.
#[no_mangle]
pub extern "C" fn gsvr_pcm_abi() -> u32 {
    1
}

fn mono_len(nsamples: usize, ch: usize) -> usize {
    if ch > 1 { nsamples / ch } else { nsamples }
}

/// Number of float32 samples gsvr_pcm_mix writes for `len` raw bytes (sw 1 or 2, ch >= 1, step >= 1); -1 on bad arguments.
#[no_mangle]
pub extern "C" fn gsvr_pcm_out_len(len: usize, ch: u32, sw: u32, step: u32) -> i64 {
    if ch < 1 || step < 1 || (sw != 1 && sw != 2) || (sw == 2 && len % 2 != 0) {
        return -1;
    }
    let ns = len / sw as usize;
    let m = mono_len(ns, ch as usize);
    (if step > 1 { (m + step as usize - 1) / step as usize } else { m }) as i64
}

#[inline]
fn sample(raw: &[u8], sw: u32, i: usize) -> i64 {
    if sw == 1 {
        ((raw[i] as i64) - 128) << 8
    } else {
        i16::from_le_bytes([raw[2 * i], raw[2 * i + 1]]) as i64
    }
}

/// Mixes `len` raw bytes into `out` (capacity `out_cap` floats). Returns the number of floats written, or -1 on bad arguments / too small a buffer.
///
/// # Safety
/// `raw` must point to `len` readable bytes and `out` to `out_cap` writable f32 (the ctypes caller guarantees both).
#[no_mangle]
pub unsafe extern "C" fn gsvr_pcm_mix(raw: *const u8, len: usize, ch: u32, sw: u32, step: u32, out: *mut f32, out_cap: usize) -> i64 {
    let need = gsvr_pcm_out_len(len, ch, sw, step);
    if need < 0 || (need as usize) > out_cap || (len > 0 && raw.is_null()) || (need > 0 && out.is_null()) {
        return -1;
    }
    let raw: &[u8] = if len == 0 { &[] } else { std::slice::from_raw_parts(raw, len) };
    let out: &mut [f32] = if need == 0 { &mut [] } else { std::slice::from_raw_parts_mut(out, need as usize) };
    let ch = ch as usize;
    let step = step as usize;
    let ns = len / sw as usize;
    let m = mono_len(ns, ch);
    // mono sample j
    let mono = |j: usize| -> i64 {
        if ch > 1 {
            let mut s: i64 = 0;
            for k in 0..ch {
                s += sample(raw, sw, j * ch + k);
            }
            ((s as f64) / (ch as f64)) as i64
        } else {
            sample(raw, sw, j)
        }
    };
    if step <= 1 {
        for j in 0..m {
            out[j] = ((mono(j) as f64) / 32768.0) as f32;
        }
    } else {
        let mut o = 0;
        let mut j = 0;
        while j < m {
            let e = if j + step < m { j + step } else { m };
            let mut s: i64 = 0;
            for t in j..e {
                s += mono(t);
            }
            let v = ((s as f64) / ((e - j) as f64)) as i64;
            out[o] = ((v as f64) / 32768.0) as f32;
            o += 1;
            j = e;
        }
    }
    need
}
