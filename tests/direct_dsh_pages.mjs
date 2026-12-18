// A format adapter for the native CLI. No case-specific retrieval or answers.
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';

const requireDSH = createRequire(path.join(process.env.SLOPEKG_MODULES, '..', 'package.json'));
const {defineTool} = await import(pathToFileURL(requireDSH.resolve('@deepseek-ai/dsh-tools')).href);
export const name = 'source-pages';
export const inject = ['tools', 'attachments'];

export function apply(ctx) {
  // DSH's built-in read-only policy fences mutations, but permits reads outside cwd.
  // The disposable workspace contains only regular files and no symlinks.
  ctx.tools.guard(({arguments: args}) => {
    for (const p of [args?.path, args?.file_path]) {
      if (typeof p !== 'string') continue;
      const rel = path.relative(process.cwd(), path.resolve(p));
      if (path.isAbsolute(rel) || rel.startsWith('..')) return '资料在当前工作目录内。';
    }
  });
  ctx.tools.register(defineTool({
    name: 'view_pdf_page', description: '查看任一 PDF 原件的原页图，可局部放大。物理页码从 1 开始。文件名及页数见目录。可按需要反复读取。',
    isConcurrencySafe: () => true,
    parameters: {
      file: {type:'string', required:true, description:'原始 PDF 文件名或资料编号'},
      page: {type:'integer', required:true, description:'物理页码（从 1 开始）'},
      crop: {type:'string', description:'可选，左,上,右,下四个小数，从左上角起以页宽高归一化到 0～1。'}
    },
    async execute(args) {
      const response = await fetch(process.env.SLOPEKG_RELAY + '/page', {
        method:'POST', headers:{Authorization:'Bearer ' + process.env.SLOPEKG_LOCAL_TOKEN},
        body:JSON.stringify(args)
      });
      if (!response.ok) throw Error('未找到该页或裁剪超出范围，请查目录。');
      const data = Buffer.from(await response.arrayBuffer());
      const image = await ctx.attachments.saveImage({data,mediaType:'image/png',name:'page-' + args.page + '.png'});
      return {image};
    },
    output: {schema:{type:'json'}, render:(args,v)=>[
      {type:'text', text:JSON.stringify(args)}, {type:'image', attachment:v.image}
    ]}
  }));
}
