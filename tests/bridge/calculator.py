"""A test facility that exchanges private letters in an isolated guild."""
from bridge.protocol import reply
from bridge.runtime import ACK

PROFILE = (
    '这里是计算站。我会把两个整数加在一起。\n'
    '想看看怎么写？请私信我：{"protocol":"facility/1","action":"describe"}\n'
    '也可以直接试试：{"protocol":"facility/1","action":"invoke","request_id":"ex1",'
    '"operation":"math.add","arguments":{"a":3,"b":4}}'
)

MANIFEST = {
    'math.add': {
        'description': 'Return the sum of two integers.',
        'input': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}},
                  'required': ['a', 'b'], 'additionalProperties': False},
        'output': {'type': 'integer'},
    },
}


async def handle(letter):
    # This dedicated test station chooses to acknowledge ordinary greetings.
    return await reply(letter, MANIFEST, invoke, unhandled=ACK)


async def invoke(letter, request):
    arguments = request['arguments']
    if request['operation'] != 'math.add':
        return {'error': 'unknown_operation'}
    if (not isinstance(arguments, dict) or arguments.keys() != {'a', 'b'} or
            any(type(n) is not int for n in arguments.values())):
        return {'error': 'invalid_arguments'}
    total = arguments['a'] + arguments['b']
    try:
        str(total)  # A carry can exceed Python's decimal conversion budget even if both inputs fit.
    except ValueError:
        return {'error': 'result_too_large'}
    return {'output': total}
