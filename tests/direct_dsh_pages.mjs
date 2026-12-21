// A format adapter for the native CLI. No case-specific retrieval or answers.
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const requireDSH = createRequire(path.join(process.env.SLOPEKG_MODULES, '..', 'package.json'));
const {defineTool} = await import(pathToFileURL(requireDSH.resolve('@deepseek-ai/dsh-tools')).href);
export const name = 'source-pages';
export const inject = ['tools', 'attachments'];

export function apply(ctx) {
  const prompts = JSON.parse(process.env.SLOPEKG_PAGE_PROMPTS);
  // DSH's built-in read-only policy fences mutations, but permits reads outside cwd.
  // The disposable workspace contains only regular files and no symlinks.
  ctx.tools.guard(({arguments: args}) => {
    for (const p of [args?.path, args?.file_path]) {
      if (typeof p !== 'string') continue;
      const rel = path.relative(process.cwd(), path.resolve(p));
      if (path.isAbsolute(rel) || rel.startsWith('..')) return prompts.scope;
    }
  });
  ctx.tools.register(defineTool({
    name: 'view_pdf_page', description: prompts.description,
    isConcurrencySafe: () => true,
    parameters: {
      file: {type:'string', required:true, description:prompts.file},
      page: {type:'integer', required:true, description:prompts.page},
      crop: {type:'string', description:prompts.crop}
    },
    async execute(args) {
      const response = await fetch(process.env.SLOPEKG_RELAY + '/page', {
        method:'POST', headers:{Authorization:'Bearer ' + process.env.SLOPEKG_LOCAL_TOKEN},
        body:JSON.stringify(args)
      });
      if (!response.ok) throw Error(prompts.invalid);
      const data = Buffer.from(await response.arrayBuffer());
      const image = await ctx.attachments.saveImage({data,mediaType:'image/png',name:'page-' + args.page + '.png'});
      return {image};
    },
    output: {schema:{type:'json'}, render:(args,v)=>[
      {type:'text', text:JSON.stringify(args)}, {type:'image', attachment:v.image}
    ]}
  }));
}
