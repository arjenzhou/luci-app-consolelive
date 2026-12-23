// Shared by the rc.common command-line client and the isolated ucode helper.
import * as fs from 'fs';

const base = getenv('IPKG_INSTROOT');

export function error() {
	return null;
};

export function connect() {
	return {
		call: (object, op, data) => {
			if (object == 'network.interface.lan' && op == 'status')
				return { up: !getenv('OFFLINE'), l3_device: 'br-lan',
					'ipv4-address': [ { address: '192.168.50.1', mask: 24 } ] };
			assert(object == 'service' && (data.name == 'consolelive' || data.name == 'livepanel'));
			let file = base + '/' + data.name + '.json';
			if (getenv('REJECT') == op)
				die('rejected operation');
			if (op == 'list') {
				let reply = {};
				if (fs.access(file))
					reply[data.name] = json(fs.readfile(file));
				return reply;
			}
			if (op == 'set')
				fs.writefile(file, sprintf('%J', data));
			else if (op == 'delete')
				fs.unlink(file);
			else
				die('unexpected service method');
			let log = fs.open(base + '/actions', 'a');
			log.write(op + ' ' + data.name + '\n');
			log.close();
		},
		disconnect: () => {}
	};
};
