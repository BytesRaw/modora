// SPDX-License-Identifier: Apache-2.0
/**
 * Exact amounts: rounding, splitting and taxes, the same as `modora.tools.amounts` on the
 * server (which explains the rules) and as in SQL. Amounts are counted in units of a currency,
 * whole numbers of its smallest step, and what lies between is a fraction of whole numbers.
 * `packages/modora/tests/tools/amount_vectors.json` holds what all three must answer.
 */

type Fraction = readonly [bigint, bigint]; // the second is more than zero, without a common factor

export interface Tax {
  id: number;
  /** Percent of the price. */
  rate?: number;
  /** An amount for each unit of the quantity, instead of a rate. */
  fixed?: number | null;
  /** It is in the price already. */
  included?: boolean;
  /** The taxes after it (by `sequence`, then `id`) are also paid on it. */
  inBase?: boolean;
  sequence?: number;
}

export interface TaxedLine {
  price: number;
  quantity?: number;
  /** In percent. */
  discount?: number;
  taxes?: readonly Tax[];
}

export interface LineTaxes {
  untaxed: number;
  total: number;
  /** By the id of the tax. */
  taxes: Record<number, number>;
}

export interface Taxes extends LineTaxes {
  tax: number;
  lines: LineTaxes[];
  /** What each tax was computed on. */
  bases: Record<number, number>;
}

const abs = (n: bigint) => (n < 0n ? -n : n);
const DIGITS = 15;

/** The decimal number a float stands for, as a fraction: 0.1 is a tenth, and the digits a float
 * cannot hold are noise. */
function exact(value: number): Fraction {
  if (!Number.isFinite(value)) throw new RangeError(`${value} is not an amount`); // not shown
  const [mantissa, power = "0"] = String(Math.abs(value)).split("e");
  const [whole, decimals = ""] = mantissa.split(".");
  let digits = BigInt(whole + decimals);
  let exponent = Number(power) - decimals.length;
  const extra = digits.toString().length - DIGITS;
  if (extra > 0 && Math.abs(value) < 1e12) {
    const cut = 10n ** BigInt(extra);
    digits = (2n * digits + cut) / (2n * cut);
    exponent += extra;
  }
  if (value < 0) digits = -digits;
  return exponent >= 0 ? [digits * 10n ** BigInt(exponent), 1n] : reduced(digits, 10n ** BigInt(-exponent));
}

function gcd(a: bigint, b: bigint): bigint {
  while (b) [a, b] = [b, a % b];
  return a;
}

function reduced(top: bigint, bottom: bigint): Fraction {
  const common = gcd(abs(top), bottom) || 1n;
  return [top / common, bottom / common];
}

const plus = (a: Fraction, b: Fraction): Fraction => reduced(a[0] * b[1] + b[0] * a[1], a[1] * b[1]);
const minus = (a: Fraction, b: Fraction): Fraction => plus(a, [-b[0], b[1]]);
const times = (a: Fraction, b: Fraction): Fraction => reduced(a[0] * b[0], a[1] * b[1]);
/** `b` is more than zero. */
const over = (a: Fraction, b: Fraction): Fraction => reduced(a[0] * b[1], a[1] * b[0]);
const ZERO: Fraction = [0n, 1n];
const ONE: Fraction = [1n, 1n];
const PERCENT: Fraction = [1n, 100n];

/** `top / bottom` as a whole number, half away from zero. */
function nearest(top: bigint, bottom: bigint): bigint {
  const found = (2n * abs(top) + bottom) / (2n * bottom);
  return top < 0n ? -found : found;
}

const floor = (top: bigint, bottom: bigint) => (top - (((top % bottom) + bottom) % bottom)) / bottom;
const rest = (top: bigint, bottom: bigint) => ((top % bottom) + bottom) % bottom;

function inUnits(step: Fraction, ...factors: Fraction[]): bigint {
  let [top, bottom] = [step[1], step[0]];
  for (const [n, d] of factors) [top, bottom] = [top * n, bottom * d];
  return nearest(top, bottom);
}

/** Units as the nearest float, read from its decimal digits as Python does. */
function toAmount(count: bigint, step: Fraction): number {
  // a step is a decimal number: some power of ten makes it whole
  let [top, bottom, places] = [abs(count) * step[0], step[1], 0];
  while (top % bottom) [top, places] = [top * 10n, places + 1];
  const value = Number(`${top / bottom}e-${places}`);
  return count < 0n ? -value : value;
}

/** `value` rounded to a multiple of `step`, half away from zero. */
export function roundAmount(value: number, step = 0.01): number {
  return multiplyAmounts([value], step);
}

/** The product of `factors` rounded once: a quantity times a price. */
export function multiplyAmounts(factors: readonly number[], step = 0.01): number {
  const unit = exact(step);
  return toAmount(inUnits(unit, ...factors.map(exact)), unit);
}

/** The sum of amounts, without the noise adding floats leaves (0.1 + 0.2). */
export function addAmounts(values: readonly number[]): number {
  let total = ZERO;
  for (const value of values) total = plus(total, exact(value));
  return toAmount(total[0], [1n, total[1]]);
}

/** Whole numbers for the fractions `tops[i] / bottom` which add up to their rounded sum. */
function share(tops: readonly bigint[], bottom: bigint): bigint[] {
  const total = tops.reduce((sum, top) => sum + top, 0n);
  const parts = tops.map((top) => floor(top, bottom));
  const missing = Number(nearest(total, bottom) - parts.reduce((sum, part) => sum + part, 0n));
  if (missing) {
    const turn = total < 0n ? -1 : 1;
    const rests = tops.map((top) => rest(top, bottom));
    const order = tops.map((_top, i) => i);
    order.sort((a, b) => {
      if (rests[a] !== rests[b]) return rests[a] > rests[b] ? -1 : 1;
      if (tops[a] !== tops[b]) return tops[a] > tops[b] ? -1 : 1;
      return turn * (a - b);
    });
    for (const i of order.slice(0, missing)) parts[i] += 1n;
  }
  return parts;
}

const lcm = (a: bigint, b: bigint) => (a / gcd(a, b)) * b;

/** `total` split in proportion to `weights`: the parts add up to it to the last digit. Weights
 * that add up to nothing count as equal ones. */
export function splitAmount(total: number, weights: readonly number[], step = 0.01): number[] {
  if (!weights.length) return [];
  const unit = exact(step);
  const fractions = weights.map(exact);
  const common = fractions.reduce((found, [, bottom]) => lcm(found, bottom), 1n);
  let whole = fractions.map(([top, bottom]) => top * (common / bottom));
  let bottom = whole.reduce((sum, weight) => sum + weight, 0n);
  if (!bottom) [whole, bottom] = [weights.map(() => 1n), BigInt(weights.length)];
  const count = inUnits(unit, exact(total)) * (bottom > 0n ? 1n : -1n);
  return share(whole.map((weight) => count * weight), abs(bottom)).map((part) => toAmount(part, unit));
}

/** A tax as a sum: a factor of the amount of the line (`null`) and one of each fixed tax. */
type Terms = Map<number | null, Fraction>;

function ordered(taxes: readonly Tax[]): Tax[] {
  return [...new Map(taxes.map((tax) => [tax.id, tax])).values()].sort((a, b) => (a.sequence ?? 0) - (b.sequence ?? 0) || a.id - b.id);
}

const isFixed = (tax: Tax) => tax.fixed !== undefined && tax.fixed !== null;

function addTerms(to: Terms, terms: Terms): Terms {
  const sum: Terms = new Map(to);
  for (const [key, factor] of terms) sum.set(key, plus(sum.get(key) ?? ZERO, factor));
  return sum;
}

function termsOf(taxes: readonly Tax[]): Terms[] {
  const byNet: Terms[] = [];
  let base: Terms = new Map([[null, ONE]]);
  let inside: Terms = new Map([[null, ONE]]);
  for (const tax of taxes) {
    let terms: Terms;
    if (isFixed(tax)) terms = new Map([[tax.id, ONE]]);
    else {
      const rate = times(exact(tax.rate ?? 0), PERCENT);
      terms = new Map([...base].map(([key, factor]) => [key, times(rate, factor)]));
    }
    byNet.push(terms);
    if (tax.inBase) base = addTerms(base, terms);
    if (tax.included) inside = addTerms(inside, terms);
  }
  const whole = inside.get(null) as Fraction;
  if (whole[0] <= 0n) throw new RangeError("taxes in the price take all of it"); // not shown
  inside.delete(null);
  return byNet.map((terms) => {
    const ofNet = over(terms.get(null) ?? ZERO, whole);
    const found: Terms = new Map([[null, ofNet]]);
    for (const key of new Set([...terms.keys(), ...inside.keys()])) {
      if (key === null) continue;
      const factor = minus(terms.get(key) ?? ZERO, times(ofNet, inside.get(key) ?? ZERO));
      if (factor[0]) found.set(key, factor);
    }
    return found;
  });
}

/** The taxes of a document: each is computed on the sum of its lines, rounded once and shared out
 * over them, so that the lines add up to the document whatever their order. */
export function computeTaxes(lines: readonly TaxedLine[], step = 0.01): Taxes {
  const unit = exact(step);
  const plans = new Map<string, { taxes: Tax[]; terms: Terms[] }>();
  const wanted = new Map<number, { line: number; terms: [bigint, Fraction][] }[]>();
  const rows = lines.map((line, index) => {
    const quantity = exact(line.quantity ?? 1);
    const left = minus([100n, 1n], exact(line.discount ?? 0));
    const count = inUnits(unit, exact(line.price), quantity, left, PERCENT);
    const key = JSON.stringify(line.taxes ?? []);
    let plan = plans.get(key);
    if (!plan) {
      const taxes = ordered(line.taxes ?? []);
      plan = { taxes, terms: termsOf(taxes) };
      plans.set(key, plan);
    }
    const fixed = new Map(plan.taxes.filter(isFixed).map((tax) => [tax.id, inUnits(unit, exact(tax.fixed as number), quantity)]));
    plan.taxes.forEach((tax, i) => {
      const terms = [...(plan as { terms: Terms[] }).terms[i]].map(([of, factor]): [bigint, Fraction] => [of === null ? count : (fixed.get(of) as bigint), factor]);
      const found = wanted.get(tax.id);
      if (found) found.push({ line: index, terms });
      else wanted.set(tax.id, [{ line: index, terms }]);
    });
    return { count, taxes: plan.taxes, parts: new Map<number, bigint>() };
  });
  for (const [id, taxed] of wanted) {
    const bottom = taxed.reduce((found, { terms }) => terms.reduce((all, [, factor]) => lcm(all, factor[1]), found), 1n);
    const tops = taxed.map(({ terms }) => terms.reduce((sum, [n, [top, under]]) => sum + n * top * (bottom / under), 0n));
    share(tops, bottom).forEach((part, i) => rows[taxed[i].line].parts.set(id, part));
  }
  const totals = new Map<number, bigint>();
  const bases = new Map<number, bigint>();
  let [untaxed, total] = [0n, 0n];
  const result = rows.map(({ count, taxes, parts }): LineTaxes => {
    const part = (tax: Tax) => parts.get(tax.id) as bigint;
    const net = taxes.reduce((left, tax) => (tax.included ? left - part(tax) : left), count);
    let [base, whole] = [net, net];
    for (const tax of taxes) {
      totals.set(tax.id, (totals.get(tax.id) ?? 0n) + part(tax));
      bases.set(tax.id, (bases.get(tax.id) ?? 0n) + base);
      if (tax.inBase) base += part(tax);
      whole += part(tax);
    }
    untaxed += net;
    total += whole;
    return { untaxed: toAmount(net, unit), total: toAmount(whole, unit), taxes: named(parts, unit) };
  });
  return {
    untaxed: toAmount(untaxed, unit),
    tax: toAmount(total - untaxed, unit),
    total: toAmount(total, unit),
    lines: result,
    taxes: named(totals, unit),
    bases: named(bases, unit),
  };
}

const named = (units: Map<number, bigint>, step: Fraction): Record<number, number> =>
  Object.fromEntries([...units].map(([id, count]) => [id, toAmount(count, step)]));
