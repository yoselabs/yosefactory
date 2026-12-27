declare module "node:fs" {
  export function readFileSync(path: string, enc: string): string;
}
declare module "node:url" {
  export function fileURLToPath(u: string): string;
}
