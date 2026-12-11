/** TestLookup's stand-in for elkjs: see elk.bundled.js beside this file. */
export default class ELK {
  /** Always rejects: the ELK layout engine is not shipped. */
  layout(): Promise<never>
}
