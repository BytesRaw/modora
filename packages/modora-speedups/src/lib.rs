// SPDX-License-Identifier: Apache-2.0
//! Native speedups for Modora. Each function mirrors one in `modora.tools._py_speedups`.

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyBytes, PyDate, PyDateTime, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};

fn write_str(out: &mut Vec<u8>, text: &str) {
    out.push(b'"');
    for c in text.chars() {
        match c {
            '"' => out.extend_from_slice(b"\\\""),
            '\\' => out.extend_from_slice(b"\\\\"),
            '\n' => out.extend_from_slice(b"\\n"),
            '\r' => out.extend_from_slice(b"\\r"),
            '\t' => out.extend_from_slice(b"\\t"),
            c if (c as u32) < 0x20 => out.extend_from_slice(format!("\\u{:04x}", c as u32).as_bytes()),
            c => {
                let mut buffer = [0u8; 4];
                out.extend_from_slice(c.encode_utf8(&mut buffer).as_bytes());
            }
        }
    }
    out.push(b'"');
}

fn write_value(out: &mut Vec<u8>, value: &Bound<'_, PyAny>, depth: usize) -> PyResult<()> {
    if depth > 64 {
        return Err(PyValueError::new_err("value nested too deeply"));
    }
    if value.is_none() {
        out.extend_from_slice(b"null");
    } else if let Ok(flag) = value.cast::<PyBool>() {
        out.extend_from_slice(if flag.is_true() { b"true" } else { b"false" });
    } else if let Ok(number) = value.cast::<PyInt>() {
        match number.extract::<i64>() {
            Ok(small) => out.extend_from_slice(itoa::Buffer::new().format(small).as_bytes()),
            Err(_) => out.extend_from_slice(number.str()?.to_str()?.as_bytes()),
        }
    } else if let Ok(number) = value.cast::<PyFloat>() {
        let float = number.value();
        if float.is_finite() {
            out.extend_from_slice(ryu::Buffer::new().format(float).as_bytes());
        } else {
            out.extend_from_slice(b"null"); // like modora.tools.json: no NaN or Infinity
        }
    } else if let Ok(text) = value.cast::<PyString>() {
        write_str(out, text.to_str()?);
    } else if value.is_instance_of::<PyDateTime>() || value.is_instance_of::<PyDate>() {
        let iso = value.call_method0("isoformat")?;
        write_str(out, iso.cast::<PyString>()?.to_str()?);
    } else if let Ok(items) = value.cast::<PyList>() {
        out.push(b'[');
        for (index, item) in items.iter().enumerate() {
            if index > 0 {
                out.push(b',');
            }
            write_value(out, &item, depth + 1)?;
        }
        out.push(b']');
    } else if let Ok(items) = value.cast::<PyTuple>() {
        out.push(b'[');
        for (index, item) in items.iter().enumerate() {
            if index > 0 {
                out.push(b',');
            }
            write_value(out, &item, depth + 1)?;
        }
        out.push(b']');
    } else if let Ok(mapping) = value.cast::<PyDict>() {
        out.push(b'{');
        for (index, (key, item)) in mapping.iter().enumerate() {
            if index > 0 {
                out.push(b',');
            }
            let key = key
                .cast::<PyString>()
                .map_err(|_| PyTypeError::new_err("JSON object keys must be strings"))?;
            write_str(out, key.to_str()?);
            out.push(b':');
            write_value(out, &item, depth + 1)?;
        }
        out.push(b'}');
    } else {
        return Err(PyTypeError::new_err(format!(
            "cannot encode {} as JSON",
            value.get_type().name()?
        )));
    }
    Ok(())
}

/// Encode rows (sequences of values, in the order of `columns`) as a JSON array of objects:
/// the same bytes' meaning as `modora.tools.json.dumps([dict(zip(columns, row)) for row in rows])`,
/// without building the dicts.
#[pyfunction]
fn encode_rows<'py>(
    py: Python<'py>,
    columns: Vec<String>,
    rows: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    let mut keys: Vec<Vec<u8>> = Vec::with_capacity(columns.len());
    for name in &columns {
        let mut key = Vec::with_capacity(name.len() + 3);
        write_str(&mut key, name);
        key.push(b':');
        keys.push(key);
    }
    let mut out: Vec<u8> = Vec::with_capacity(1024);
    out.push(b'[');
    for (index, row) in rows.try_iter()?.enumerate() {
        let row = row?;
        if index > 0 {
            out.push(b',');
        }
        out.push(b'{');
        let count = row.len()?;
        if count != columns.len() {
            return Err(PyValueError::new_err(format!(
                "row {index} has {count} values for {} columns",
                columns.len()
            )));
        }
        for (position, key) in keys.iter().enumerate() {
            if position > 0 {
                out.push(b',');
            }
            out.extend_from_slice(key);
            write_value(&mut out, &row.get_item(position)?, 0)?;
        }
        out.push(b'}');
    }
    out.push(b']');
    Ok(PyBytes::new(py, &out))
}

#[pymodule(gil_used = false)]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(encode_rows, module)?)?;
    module.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
